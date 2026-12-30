"""PostgreSQL databases, with row permissions enforced by the database itself."""
import base64
import datetime
import decimal
import hashlib
import hmac
import json
import re
import time

import psycopg
from psycopg import sql as pgsql

from ..core import Item, SourceError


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
-- callers share one login, so nobody may watch another caller's running queries
revoke select on pg_catalog.pg_stat_activity from public;
revoke execute on function pg_catalog.pg_stat_get_activity(int) from public;
"""


class Postgres:
    """Answers SQL. Row permissions are enforced inside the database, never by reading the SQL.

    The caller's identity is signed. SQL written by the model can overwrite the setting that holds
    it, but cannot sign a different identity, so row policies built on guard.claim() stay correct.
    """

    def __init__(self, dsn, secret=None, name="database", notes="", open_tables=(), max_rows=200, seconds=5, guarded=True):
        self.dsn, self.secret, self.name, self.notes = dsn, secret, name, notes
        self.max_rows, self.seconds = max_rows, seconds
        if guarded and (problems := self.doctor(set(open_tables))):
            raise RuntimeError("this database login is not safe to use:\n- " + "\n- ".join(problems))
        self.schema_text = self._schema()

    @staticmethod
    def install(admin_dsn, secret):
        with psycopg.connect(admin_dsn, autocommit=True) as c:
            c.execute(GUARD_SQL)
            c.execute("delete from guard.secret")
            c.execute("insert into guard.secret values (%s)", [secret])

    def doctor(self, open_tables=frozenset()):
        """Find the setups in which row permissions would silently not apply."""
        with psycopg.connect(self.dsn) as c:
            out = []
            sup, bypass = c.execute("select rolsuper, rolbypassrls from pg_roles where rolname = current_user").fetchone()
            if sup or bypass:
                out.append("the login can bypass row permissions")
            if c.execute("select 1 from pg_auth_members where member = (select oid from pg_roles where rolname = current_user)").fetchone():
                out.append("the login belongs to other roles and could switch to them")
            q = """select n.nspname || '.' || c.relname, c.relkind::text, c.relrowsecurity,
                          pg_get_userbyid(c.relowner) = current_user, coalesce(array_to_string(c.reloptions, ','), '')
                   from pg_class c join pg_namespace n on n.oid = c.relnamespace
                   where n.nspname not in ('pg_catalog', 'information_schema') and n.nspname not like 'pg_toast%'
                     and c.relkind in ('r','p','v','m','f') and has_schema_privilege(n.oid, 'usage')
                     and has_any_column_privilege(c.oid, 'select')"""
            for name, kind, rls, owner, opts in c.execute(q).fetchall():
                if name in open_tables or name.removeprefix("public.") in open_tables:
                    continue
                if owner:
                    out.append(f"the login owns {name}, so its row permissions do not apply")
                elif kind == "v" and not re.search(r"security_invoker=(true|on|1)", opts):
                    out.append(f"view {name} runs with its owner's permissions")
                elif kind in "mf":
                    out.append(f"{name} cannot have row permissions")
                elif kind in "rp" and not rls:
                    out.append(f"table {name} has no row permissions")
            q = """select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                   where p.prosecdef and n.nspname not in ('pg_catalog', 'guard') and has_function_privilege(p.oid, 'execute')
                     and has_schema_privilege(n.oid, 'usage')"""
            out += [f"function {r[0]} runs with its owner's permissions" for r in c.execute(q).fetchall()]
            return out

    def _schema(self):
        with psycopg.connect(self.dsn) as c:
            rows = c.execute("""
                select n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), col_description(c.oid, a.attnum)
                from pg_class c join pg_namespace n on n.oid = c.relnamespace join pg_attribute a on a.attrelid = c.oid
                where n.nspname not in ('pg_catalog', 'information_schema', 'guard') and c.relkind in ('r','p','v')
                  and a.attnum > 0 and not a.attisdropped and has_column_privilege(c.oid, a.attnum, 'select')
                  and has_schema_privilege(n.oid, 'usage')
                order by 1, 2, a.attnum""").fetchall()
        tables = {}
        for ns, t, col, typ, note in rows:
            tables.setdefault(t if ns == "public" else f"{ns}.{t}", []).append(f"{col} {typ}" + (f" -- {note}" if note else ""))
        return "\n".join(f"{t}(\n  " + ",\n  ".join(c) + ")" for t, c in tables.items())

    def describe(self, caller, allow):
        return (f"A PostgreSQL database. Input: one SELECT statement. At most {self.max_rows} rows come back.\n"
                f"You only see rows this caller may see.\n{self.schema_text}\n{self.notes}")

    def sign(self, caller):
        body = base64.b64encode(json.dumps({**caller.claims, "id": caller.id, "exp": time.time() + 60}).encode()).decode()
        return body + "." + hmac.new(self.secret.encode(), body.encode(), hashlib.sha256).hexdigest()

    def fetch(self, caller, text, allow):
        query = text.strip().rstrip(";").strip()
        try:
            with psycopg.connect(self.dsn) as c:
                c.read_only = True
                c.execute("select set_config('statement_timeout', %s, true)", [f"{int(self.seconds * 1000)}"])
                if self.secret:
                    c.execute("select set_config('app.caller', %s, true)", [self.sign(caller)])
                # A server-side cursor accepts exactly one SELECT: no second statement, no writes.
                with c.cursor(name="q") as cur:
                    cur.execute(pgsql.SQL(query.replace("{", "{{").replace("}", "}}")).format())
                    rows = cur.fetchmany(self.max_rows + 1)
                    cols = [d.name for d in cur.description]
        except psycopg.Error as e:
            raise SourceError(f"the database refused this: {str(e).strip()[:400]}") from None
        if len(set(cols)) < len(cols):
            raise SourceError("give every result column its own name")
        cut = len(rows) > self.max_rows
        data = [dict(zip(cols, map(_plain, r), strict=True)) for r in rows[:self.max_rows]]
        body = "\n".join(json.dumps(r, default=str) for r in data) or "(no rows)"
        return [Item(f"{self.name}: {query}", body + ("\n(more rows were left out)" if cut else ""), data)]
