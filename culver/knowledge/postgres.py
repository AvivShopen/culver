"""PostgreSQL databases, with row permissions enforced by the database itself."""
import base64
import datetime
import decimal
import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import dataclass

import psycopg
from psycopg import sql as pgsql

from ..core import Item, SourceError

logger = logging.getLogger(__name__)


def _plain(v):
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (datetime.date, datetime.datetime, datetime.time, datetime.timedelta)):
        return str(v)
    return v if isinstance(v, (int, float, str, bool, type(None), list, dict)) else str(v)


GUARD_SQL = """
create extension if not exists pgcrypto;
create schema if not exists guard;
create table if not exists guard.secret (k text not null);
create or replace function guard.claim(name text) returns text
language plpgsql stable security definer set search_path = pg_catalog, public as $$
declare raw text := current_setting('app.caller', true); body text; claims jsonb;
begin
  if raw is null or raw = '' then return null; end if;
  body := split_part(raw, '.', 1);
  if encode(hmac(body, (select k from guard.secret limit 1), 'sha256'), 'hex') <> split_part(raw, '.', 2) then return null; end if;
  claims := convert_from(decode(body, 'base64'), 'utf8')::jsonb;
  if (claims->>'exp')::float < extract(epoch from clock_timestamp()) then return null; end if;
  return claims->>name;
exception when others then return null;
end $$;
revoke all on guard.secret from public;
-- Callers share one login, so nobody may watch or stop what runs for someone else. A query that names these
-- functions is refused anyway; this is a second wall. Monitoring tools keep them through the server's own roles.
revoke select on pg_catalog.pg_stat_activity from public;
grant select on pg_catalog.pg_stat_activity to pg_monitor;
do $$ declare f record; begin
  for f in select oid::regprocedure as name, proname ~ '^pg_stat' as watches from pg_catalog.pg_proc
           where pronamespace = 'pg_catalog'::regnamespace
             and proname ~ '^pg_(stat_get_backend_.*|stat_get_activity|stat_get_progress_info|cancel_backend|terminate_backend)$' loop
    execute format('revoke execute on function %s from public', f.name);
    execute format('grant execute on function %s to %I', f.name, case when f.watches then 'pg_monitor' else 'pg_signal_backend' end);
  end loop;
end $$;
"""

# PostgreSQL shows every login a lot about the server: how big hidden tables are, what other sessions do, how
# it is set up. It cannot withhold that from one login only, so a query that names such a thing is refused.
# What counts is looked up in the server's own catalog: its system tables, the hidden columns that show where a
# row is stored, types that turn a number (oid) into the name of a table or login, and every function that takes
# such a number or does more than work on the values it is given.
INTERNALS = """
with telling as (select oid, typname from pg_type where typnamespace = 'pg_catalog'::regnamespace and typname ~ '^_?(reg|aclitem|oid$)')
select typname::text from telling
union select relname::text from pg_class where relnamespace = 'pg_catalog'::regnamespace
union select attname::text from pg_attribute where attrelid = 'pg_class'::regclass and attnum < 0
union select proname::text from pg_proc
where pronamespace = 'pg_catalog'::regnamespace
  and (provolatile <> 'i'  -- 'i': the result depends on nothing but the input
       or exists (select from telling t where t.oid = prorettype or t.oid = any (proargtypes)))
  and 'internal'::regtype <> all (proargtypes::oid[])  -- SQL cannot call these
"""
# Names from that list which a question about data does need. They depend on more than their input, such as the
# clock or the time zone, but tell nothing about the server. The last line holds common names of columns; the
# functions called so are harmless.
NEEDED = frozenset("""
age array_sample array_shuffle array_to_json array_to_string concat concat_ws convert convert_from convert_to date date_add
date_part date_subtract date_trunc enum_first enum_last enum_range extract format gen_random_uuid generate_series int8 length
make_timestamptz max min money now numeric overlaps phraseto_tsquery plainto_tsquery quote_literal quote_nullable random
random_normal regconfig row_to_json time timestamp timestamptz timetz timezone to_char to_date to_json to_jsonb to_number to_timestamp
to_tsquery to_tsvector transaction_timestamp ts_headline websearch_to_tsquery xml xml_is_well_formed
cash_in cash_out date_in date_out oid time_in version""".split())

HELPERS = """
select p.oid::int8, p.proname, n.nspname = 'guard', p.provolatile = 'i',
       case when l.lanname in ('sql', 'plpgsql') and p.prokind <> 'a' then pg_get_functiondef(p.oid) end
from pg_proc p join pg_namespace n on n.oid = p.pronamespace join pg_language l on l.oid = p.prolang
where n.nspname not in ('pg_catalog', 'information_schema')
"""

# Changes whenever a function, a schema or the login itself is changed.
FINGERPRINT = """
select concat_ws(' ', rolsuper, rolbypassrls, (select count(*) from pg_auth_members where member = r.oid),
  (select md5(string_agg(oid::text || xmin::text, ' ' order by oid)) from pg_namespace),
  (select md5(string_agg(oid::text || xmin::text, ' ' order by oid)) from pg_proc where oid >= 16384))
from pg_roles r where rolname = current_user
"""

TABLES = """
select n.nspname || '.' || c.relname, c.relkind::text, c.relrowsecurity, pg_get_userbyid(c.relowner) = current_user,
  coalesce(array_to_string(c.reloptions, ','), ''), case when c.relkind = 'v' then pg_get_viewdef(c.oid) end,
  (select jsonb_agg(jsonb_build_array(p.polpermissive, coalesce(pg_get_expr(p.polqual, p.polrelid), 'true'), array(
     select refobjid::int8 from pg_depend where classid = 'pg_policy'::regclass and objid = p.oid and refclassid = 'pg_proc'::regclass)))
   from pg_policy p where p.polrelid = c.oid and p.polcmd in ('r', '*')
     and p.polroles && array[0, (select oid from pg_roles where rolname = current_user)]::oid[])
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname not in ('pg_catalog', 'information_schema') and n.nspname not like 'pg_toast%'
  and c.relkind in ('r','p','v','m','f','S') and has_schema_privilege(n.oid, 'usage') and has_any_column_privilege(c.oid, 'select')
"""
TOUCHED = " and c.oid = any (array(select relation from pg_locks where pid = pg_backend_pid() and locktype = 'relation'))"

# Rows arrive until their size adds up to the limit. After that only "fits = false" is sent, so a huge row never leaves the server.
CAPPED = pgsql.SQL("""select s.fits, r.* from (
  select whole_row_, sum(octet_length(whole_row_::text)) over (rows unbounded preceding) <= {limit} as fits from (
{query}
) whole_row_) s left join lateral (select (s.whole_row_).*) r on s.fits""")

LOOK = .3  # seconds for a query of our own
NAMES = "/* names of the request that are in this database; look for any others elsewhere */ "
QUICK = 1_000_000  # bytes of a table that can be searched for names without anybody noticing the wait
SHORT_LIST = 30  # rows of a table that everyone may see, such as the articles: up to here a model gets to see all of them

# Kinds of error that are about the query, so the model can act on them. Others may name hosts, files or logins.
QUERY_ERRORS = ("0A", "21", "22", "25", "34", "42", "54")


def _words(text):
    return " ".join(re.findall(r"[^\W\d]\w*", text.lower()))


def _uses(text, names):
    """Which of these names a text holds. Quotes, strings and comments count too, so nothing can hide there."""
    words = _words(text)
    # a name of several words, such as "how big", can only be a function somebody made
    return names & set(words.split()) | {n for n in names if " " in n and f" {n} " in f" {words} "}


@dataclass(frozen=True)
class _Known:
    """What the last check found out about the database."""
    at: float
    fingerprint: str
    internals: frozenset  # names a query may not use
    signed: frozenset  # functions that ask for the signed claim
    problems: tuple  # reasons to refuse every query
    schema_text: str
    undescribed: dict  # (schema, table) -> text columns without a comment
    lists: tuple  # a query for each short table that everyone may see
    texts: tuple  # (schema, table, column) of the text columns in tables that are quick to read as a whole


def _claim(value):
    """A claim that JSON has no form for. The groups of a person often come as a set."""
    return sorted(value) if isinstance(value, set | frozenset) else str(value)


def _short(schema, table):
    return table if schema == "public" else f"{schema}.{table}"


def _names_in(words, columns):
    """One query for the values that stand among these words, such as the name of a customer. PostgreSQL, unlike a model, knows
    all of them. A value counts from the start of a word on, so "Deep pump" is found in "deep pumps"."""
    one = pgsql.SQL("""select distinct {where} as found_in, {column} collate "default" as value,
                       ' ' || btrim(regexp_replace(lower({column} collate "default"), '\\W+', ' ', 'g')) as plain
                       from {table} where length({column}) between 3 and 60""")
    parts = [one.format(where=pgsql.Literal(f"{_short(schema, table)}.{column}"), column=pgsql.Identifier(column),
                        table=pgsql.Identifier(schema, table)) for schema, table, column in columns]
    query = pgsql.SQL("""select found_in, value from ({parts}) f, (select {words} as request) q
                         where plain <> ' ' and position(plain in request) > 0 order by 1, 2 limit 20""")
    return NAMES + query.format(parts=pgsql.SQL(" union all ").join(parts), words=pgsql.Literal(" " + " ".join(words))).as_string()


def _examples_of(tables):
    """One query for the values of each column that takes only a few and repeats them, so names of people or customers
    seldom show up. It returns a list for each table, with the values of each column or null."""
    few = pgsql.SQL("""case when count(distinct {c}) <= 8 and count({c}) >= 3 * count(distinct {c}) and max(length({c})) <= 40
                       then array_agg(distinct {c}) filter (where {c} <> '') end""")
    one = pgsql.SQL("(select json_build_array({values}) from (select {cols} from {table} limit 500) t)")
    comma, parts = pgsql.SQL(", "), []
    for table, names in tables:
        cols = [pgsql.Identifier(n) for n in names]
        parts.append(one.format(values=comma.join(few.format(c=c) for c in cols), cols=comma.join(cols), table=pgsql.Identifier(*table)))
    return pgsql.SQL("select ") + comma.join(parts)


class Postgres:
    """Answers SQL. Row permissions are enforced inside the database, never by reading the SQL.

    The caller's identity is signed. SQL written by the model can overwrite the setting that holds
    it, but cannot sign a different identity, so row policies built on guard.claim() stay correct.

    What a caller can still find out, whatever the row permissions say:
    - names: of the tables and columns this login may read, of the database and the login, and whether a table
      of a guessed name exists and with which columns. A name that is itself a secret needs another database.
    - from how long an answer takes, roughly how much is hidden.
    A query can also keep the database busy, for at most the given seconds.

    open_tables need no row permissions: everyone may see them. open_functions may be used in a query although
    they do more than work on their input, such as unaccent from an extension. The whole check of the database is
    repeated every recheck seconds. What each query touched is checked every time, so a table that was added or
    opened up a moment ago is refused as well.
    """

    def __init__(self, dsn, secret=None, name="database", notes="", open_tables=(), max_rows=200, seconds=5, guarded=True,
                 open_functions=(), max_bytes=200_000, recheck=60):
        self.dsn, self.secret, self.name, self.notes = dsn, secret, name, notes
        self.max_rows, self.max_bytes, self.seconds, self.recheck = max_rows, max_bytes, seconds, recheck
        self.slow_since = None  # when the check was made after which looking for names took too long
        self.guarded, self.open_tables, self.open_functions = guarded, set(open_tables), set(open_functions)
        if guarded and (problems := self.doctor(self.open_tables)):
            raise RuntimeError("this database login is not safe to use:\n- " + "\n- ".join(problems))
        with psycopg.connect(dsn) as c:
            self.known = self._check(c)

    @staticmethod
    def install(admin_dsn, secret):
        with psycopg.connect(admin_dsn, autocommit=True) as c:
            c.execute(GUARD_SQL)
            c.execute("delete from guard.secret")
            c.execute("insert into guard.secret values (%s)", [secret])

    def doctor(self, open_tables=frozenset()):
        """Find the setups in which row permissions would silently not apply."""
        with psycopg.connect(self.dsn) as c:
            internals, signed = self._functions(c)
            return self._login_problems(c) + self._table_problems(c, internals, signed, open_tables)

    def _check(self, c):
        """Look at the whole database again. Table problems are only logged here, since every query looks at its own tables."""
        c.execute("select set_config('statement_timeout', '0', true)")
        fingerprint = c.execute(FINGERPRINT).fetchone()[0]  # taken first, so a change made during the check is noticed later
        internals, signed = self._functions(c)
        problems = self._login_problems(c) if self.guarded else []
        for p in problems + (self._table_problems(c, internals, signed, self.open_tables) if self.guarded else []):
            logger.error("source %s is not safe: %s", self.name, p)
        self.known = _Known(time.monotonic(), fingerprint, internals, signed, tuple(problems), *self._schema(c, internals))
        return self.known

    def _functions(self, c):
        """The names a query may not use, and the functions that ask for the signed claim."""
        internals = {_words(n) for (n,) in c.execute(INTERNALS) if n not in NEEDED and not n.startswith("json")}
        # Which rows a sample picks shows where they are stored; the age of an xid shows how much others write.
        internals = (internals | {"tablesample", "xid"}) - self.open_functions
        helpers = c.execute(HELPERS).fetchall()
        size = 0
        while size != len(internals):  # a helper that uses a refused name, or runs its input as SQL, is refused as well
            size = len(internals)
            internals |= {_words(name) for _, name, guard, pure, text in helpers if not guard and name not in self.open_functions
                          and (_uses(text, internals | {"execute"}) if text else not pure and name not in NEEDED)}
        signed = {oid for oid, name, guard, _, text in helpers if (guard and name == "claim") or (text and "guard.claim" in text)}
        return frozenset(internals), frozenset(signed)

    def _login_problems(self, c):
        out = []
        sup, bypass = c.execute("select rolsuper, rolbypassrls from pg_roles where rolname = current_user").fetchone()
        if sup or bypass:
            out.append("the login can bypass row permissions")
        if c.execute("select 1 from pg_auth_members where member = (select oid from pg_roles where rolname = current_user)").fetchone():
            out.append("the login belongs to other roles and could switch to them")
        q = """select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace
               where p.prosecdef and n.nspname not in ('pg_catalog', 'guard') and has_function_privilege(p.oid, 'execute')
                 and has_schema_privilege(n.oid, 'usage')"""
        return out + [f"function {r[0]} runs with its owner's permissions" for r in c.execute(q).fetchall()]

    def _table_problems(self, c, internals, signed, open_tables, touched=False):
        """Tables whose row permissions would not apply: all this login can read, or only those this transaction has touched."""
        out = []
        for name, kind, rls, owner, opts, view, rules in c.execute(TABLES + TOUCHED if touched else TABLES).fetchall():
            if name in open_tables or name.removeprefix("public.") in open_tables:
                continue
            if owner:
                out.append(f"the login owns {name}, so its row permissions do not apply")
            elif kind == "v" and not re.search(r"security_invoker=(true|on|1)", opts):
                out.append(f"view {name} runs with its owner's permissions")
            elif kind in "mfS":
                out.append(f"{name} cannot have row permissions")
            elif kind in "rp" and not rls:
                out.append(f"table {name} has no row permissions")
            if view and (used := _uses(view, internals)):
                out.append(f"view {name} uses {', '.join(sorted(used))}, which a query may not")
            for permissive, rule, calls in rules or []:
                if unsigned := _uses(rule, internals):
                    out.append(f"a row rule of {name} rests on {', '.join(sorted(unsigned))}, not on the signed claim (guard.claim)")
                elif permissive and not signed & set(calls):
                    out.append(f"a row rule of {name} does not ask who is calling (guard.claim), so it is the same for everyone; "
                               "list the table in open_tables if you want that")
        return out

    def _schema(self, c, internals):
        rows = c.execute("""
            select n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), col_description(c.oid, a.attnum),
              c.relkind = 'r' and pg_table_size(c.oid) <= %s
            from pg_class c join pg_namespace n on n.oid = c.relnamespace join pg_attribute a on a.attrelid = c.oid
            where n.nspname not in ('pg_catalog', 'information_schema', 'guard') and c.relkind in ('r','p','v')
              and a.attnum > 0 and not a.attisdropped and has_column_privilege(c.oid, a.attnum, 'select')
              and has_schema_privilege(n.oid, 'usage')
            order by 1, 2, a.attnum""", [QUICK]).fetchall()
        tables, undescribed, open_ones, texts = {}, {}, {}, []
        for ns, t, col, typ, note, quick in rows:
            tables.setdefault(_short(ns, t), []).append(f"{col} {typ}" + (f" -- {note}" if note else ""))
            if quick and {_short(ns, t), f"{ns}.{t}"} & self.open_tables:
                open_ones.setdefault((ns, t), []).append(col)
            if re.fullmatch(r"text|character( varying)?(\(\d+\))?", typ):
                if quick and not _uses(f"{ns} {t} {col}", internals):  # a query with such a name would be refused
                    texts.append((len(tables[_short(ns, t)]), (ns, t, col)))
                if not note:
                    undescribed.setdefault((ns, t), []).append(col)
        text = "\n".join(f"{table}(\n  " + ",\n  ".join(columns) + ")" for table, columns in tables.items())
        first_ones = tuple(column for _, column in sorted(texts)[:40])  # of every table, before the later columns of any
        readable = {table: cols for table, cols in open_ones.items() if not _uses(' '.join([*table, *cols]), internals)}
        return text, undescribed, self._short_lists(c, readable), first_ones

    def _short_lists(self, c, tables):
        """A query for each table that everyone may see and that is short enough to show as a whole."""
        found = []
        for table, cols in list(tables.items())[:20]:
            names, as_text = [pgsql.Identifier(c) for c in cols], pgsql.SQL('{}::text collate "C"')  # so every type can be sorted
            query = pgsql.SQL("select {} from {} order by {}").format(
                pgsql.SQL(", ").join(names), pgsql.Identifier(*table), pgsql.SQL(", ").join(map(as_text.format, names)))
            try:
                with c.transaction():  # one odd table must not take the others along
                    c.execute("select set_config('statement_timeout', %s, true)", [f"{int(LOOK * 1000)}"])
                    rows = c.execute(pgsql.SQL("{} limit {}").format(query, SHORT_LIST + 1)).fetchall()
            except psycopg.Error as e:
                logger.info("source %s: %s is not shown as a whole: %s", self.name, _short(*table), type(e).__name__)
                continue
            if 0 < len(rows) <= SHORT_LIST and len(str(rows)) <= SHORT_LIST * 100:
                found.append(query.as_string())
        c.execute("select set_config('statement_timeout', '0', true)")
        return tuple(found[:5])

    @property
    def schema_text(self):
        return self.known.schema_text

    def describe(self, caller, allow):
        return "\n".join([
            f"A PostgreSQL database. Input: one SELECT statement. At most {self.max_rows} rows come back.",
            "Let one statement find the rows and do all the counting, ranking and arithmetic on them. Round only if asked to.",
            "Only a short sum with a few numbers that you already have is yours to do: never send a statement just to calculate.",
            "Join the tables you need, so that one statement brings every column you need.",
            "Give one row for each thing asked about, never a list packed into one row.",
            "You only see rows this caller may see.",
            self.schema_text, self._examples(caller) + self.notes])

    def first_look(self, caller, question, allow):
        """The names in the question that occur in the data, and the short lists that everyone may see, such as the articles.
        With both in view, a model asks for the right things at once instead of looking for them first."""
        known = self.known
        words = [w for w in re.findall(r"\w+", question.lower()) if not _uses(w, known.internals)]
        names = _names_in(words, known.texts) if words and known.texts and self.slow_since != known.at else ""
        return [*([names] if names and not _uses(names, known.internals) else []), *known.lists]

    def _glance(self, caller, query):
        """One row that helps with the description, or None. Nobody should have to wait for it."""
        def look(c):
            self._become(c, caller, .03)
            return c.execute(query).fetchone()

        try:
            return self._read(look)
        except (SourceError, psycopg.Error):  # it is only a help; the query itself will tell what is wrong
            return None

    def _examples(self, caller):
        """How values are written in text columns that nobody has described: without it, a model has to guess whether a
        region is called S or south, and a wrong guess finds nothing. Read as this caller, so it shows nothing new."""
        tables = [(t, cols[:50]) for t, cols in list(self.known.undescribed.items())[:30]]  # a function takes at most 100 values
        found = self._glance(caller, _examples_of(tables)) if tables else None
        if not found:
            return ""
        lines = [f"{_short(*table)}.{col}: {', '.join(map(repr, values))}"
                 for (table, cols), row in zip(tables, found, strict=True) for col, values in zip(cols, row, strict=True) if values]
        return "Some values that occur, as they are written:\n" + "\n".join(lines) + "\n" if lines else ""

    def sign(self, caller):
        body = base64.b64encode(json.dumps({**caller.claims, "id": caller.id, "exp": time.time() + 60}, default=_claim).encode()).decode()
        return body + "." + hmac.new(self.secret.encode(), body.encode(), hashlib.sha256).hexdigest()

    def _refuse_internals(self, query, known):
        # U&"\0070g_class" spells a name without showing it
        if (hidden := _uses(query, known.internals)) or 'u&"' in query.lower():
            raise SourceError(f"not available here: {', '.join(sorted(hidden)) or 'names written as U&'}. "
                              "A query can only ask about the data in the listed tables, not about the server")

    def _refuse_unsafe(self, problems):
        if problems:
            logger.error("source %s refused a query: %s", self.name, "; ".join(problems))
            raise SourceError("this data is not available until the owner of the database has repaired its row permissions")

    def fetch(self, caller, text, allow):
        query = text.strip().rstrip(";").strip()
        if "\x00" in query:
            raise SourceError("a query cannot contain a zero character")
        try:
            cols, rows = self._read(lambda c: self._run(c, caller, query), query)
        except psycopg.Error as e:
            if e.sqlstate == "57014" and query.startswith(NAMES):  # then nobody has to wait for it again until the next check
                self.slow_since = self.known.at
            raise self._explain(e, self._patience(query)) from None
        short = [r[1:] for r in rows if r[0]]
        data = [dict(zip(cols, map(_plain, r), strict=True)) for r in short[:self.max_rows]]
        body = "\n".join(json.dumps(r, default=str, ensure_ascii=False) for r in data) or "(no rows)"
        cut = len(rows) > len(data)
        if len(short) < len(rows):
            body += "\n(the result is too long: ask for fewer or shorter columns, such as left(column, 500))"
        return [Item(f"{self.name}: {query}", body + ("\n(more rows were left out)" if cut else ""), data, cut=cut)]

    def _read(self, work, query=""):
        """Let work(connection) read in a transaction that leaves nothing behind, if the setup is safe before and after."""
        with psycopg.connect(self.dsn) as c:
            c.read_only = True
            known = self.known
            if known.problems or time.monotonic() - known.at > self.recheck:
                known = self._check(c)
            self._refuse_unsafe(known.problems)
            self._refuse_internals(query, known)
            found = work(c)
            # Looked at after the query, so nothing that changed before or while it ran goes unnoticed.
            if self.guarded:
                if c.execute(FINGERPRINT).fetchone()[0] != known.fingerprint:
                    known = self._check(c)
                    self._refuse_unsafe(known.problems)
                    self._refuse_internals(query, known)
                self._refuse_unsafe(self._table_problems(c, known.internals, known.signed, self.open_tables, touched=True))
            c.rollback()  # so nothing a query did stays behind
        return found

    def _become(self, c, caller, seconds):
        c.execute("select set_config('statement_timeout', %s, true)", [f"{int(seconds * 1000)}"])
        if self.secret:
            c.execute("select set_config('app.caller', %s, true)", [self.sign(caller)])

    def _patience(self, query):
        """The seconds a query may take. One of our own gets less, because nobody asked for it."""
        return min(LOOK, self.seconds) if query.startswith(NAMES) or query in self.known.lists else self.seconds

    def _run(self, c, caller, query):
        self._become(c, caller, self._patience(query))
        # A server-side cursor accepts exactly one SELECT: no second statement, no writes. The query must stand
        # on its own first, so it cannot close the bracket it is put in below.
        with c.cursor(name="alone") as cur:
            cur.execute(query)
            cols = [d.name for d in cur.description or ()]
        if len(set(cols)) < len(cols):
            raise SourceError("give every result column its own name")
        with c.cursor(name="capped") as cur:
            cur.execute(CAPPED.format(limit=self.max_bytes, query=pgsql.SQL(query)))
            return cols, cur.fetchmany(self.max_rows + 1)

    def _explain(self, e, seconds):
        """What the model may know about an error. The rest goes to the log."""
        if e.sqlstate == "57014":
            return SourceError(f"the database stopped this query: it may take at most {seconds} seconds")
        if (e.sqlstate or "")[:2] in QUERY_ERRORS:
            hint = f" ({e.diag.message_hint})" if e.diag.message_hint else ""
            return SourceError(f"the database refused this: {e.diag.message_primary}{hint}")
        logger.error("source %s failed", self.name, exc_info=e)
        return SourceError("the database cannot answer right now")
