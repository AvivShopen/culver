"""Tables, such as those from CSV files, answered with SQL and without a database server."""
import json
import sqlite3
import time
from decimal import Decimal

from ..core import Item, SourceError

READING = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
LONGEST_VALUE = 1_000_000  # bytes, so that a query cannot fill the memory with one endless text
LONGEST_QUERY = 20_000


class _Sum:
    """SQLite adds up a text such as "1,200" or "n/a" as 1 or 0 without a word, which would be a wrong total. This one
    refuses. It also counts in decimals, so 0.1 and 0.2 make 0.3."""

    def __init__(self):
        self.total, self.count, self.broken = Decimal(0), 0, 0

    def step(self, value, sign=1):
        if value is None:
            return
        if not isinstance(value, int | float):
            raise TypeError("only numbers can be added up")
        self.total += sign * Decimal(repr(value))
        self.count += sign
        self.broken += sign * isinstance(value, float)

    def inverse(self, value):
        self.step(value, -1)

    def value(self):
        if not self.count:
            return None
        whole = not self.broken and abs(self.total) < 2**63
        return int(self.total) if whole else float(self.total)

    def finalize(self):
        return self.value()


class _Average(_Sum):
    def value(self):
        return float(self.total / self.count) if self.count else None


def _may(action, _first, second, *_):
    """What a query may do: read the tables that are there, and nothing else."""
    allowed = action in READING and second != "load_extension"
    return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY


def _quoted(name):
    return '"' + name.replace('"', '""') + '"'


def _values_of(claim):
    """The values of a claim as texts: a person can belong to one shop or to several."""
    values = claim if isinstance(claim, list | tuple | set | frozenset) else [claim]
    return {str(v) for v in values if v not in (None, "")}


class Tables:
    """tables: name -> (columns, rows), as folder.read_tables returns them.

    Every question gets a fresh database in memory that holds only what this person may see. So there is nothing hidden
    in it that a clever query could find. For more than some hundred thousand rows, use PostgreSQL.

    own_rows: (column, claim). A person then sees only rows whose column holds the same value as their claim, such as
    ("shop", "shop"). Whoever may "read_all" of this source sees every row. Without the claim they see none.
    Evidence from such a part says so, because "we took 19,000 euros" is wrong if it was only one of two shops, and a model
    does not always think of mentioning it.
    """

    def __init__(self, tables, name="tables", own_rows=None, max_rows=200, seconds=5, max_bytes=200_000):
        self.tables, self.name, self.own_rows = tables, name, own_rows
        self.max_rows, self.seconds, self.max_bytes = max_rows, seconds, max_bytes
        for table, (columns, _) in tables.items():
            if own_rows and own_rows[0] not in columns:  # or everybody would see all of it
                raise ValueError(f"the table {table!r} has no column {own_rows[0]!r}, so nobody could say whose rows are whose")

    def _own(self, caller, allow):
        """The values that this person's rows must have, or None if they may see every row."""
        if not self.own_rows or allow("read_all", {"type": "source", "id": self.name}):
            return None
        return _values_of(caller.claims.get(self.own_rows[1]))

    def _visible(self, caller, allow):
        own = self._own(caller, allow)
        for table, (columns, rows) in self.tables.items():
            if allow("read", {"type": "table", "id": table}):
                if own is not None:
                    at = columns.index(self.own_rows[0])
                    rows = [r for r in rows if r[at] is not None and str(r[at]) in own]
                yield table, columns, rows

    def describe(self, caller, allow):
        own = self._own(caller, allow)
        tables = [f"{_quoted(table)}(\n  " + ",\n  ".join(self._about(c, [r[i] for r in rows[:500]]) for i, c in enumerate(columns)) + ")"
                  for table, columns, rows in self._visible(caller, allow)]
        return "\n".join([
            f"Tables, asked with SQL as SQLite understands it. Input: one SELECT statement. At most {self.max_rows} rows come back.",
            "Let the query do all arithmetic, counting and ranking: never calculate from rows yourself. Round only if asked to.",
            "Join the tables you need, so that one statement brings every column you need.",
            "Give one row for each thing asked about, never a list packed into one row.",
            *([f"This person sees only a part: {self._part(own)}. Whenever you answer from it, name this part in the answer."]
              if own is not None else []),
            *(tables or ["(there is no table that this person may see)"])])

    def _part(self, own):
        return f"only {self.own_rows[0]} {' or '.join(sorted(own)) or '(none)'}"

    @staticmethod
    def _about(column, values):
        """A column with its kind, and how its values are written: without it, a model has to guess whether a region is
        called S or south, or how a date is written, and a wrong guess finds nothing."""
        values = [v for v in values if v is not None]
        if not values or not isinstance(values[0], str):
            kind = "real" if any(isinstance(v, float) for v in values) else "integer" if values else "empty"
            return f"{_quoted(column)} {kind}"
        different = sorted(set(values))
        few = len(different) <= 12 and max(map(len, different)) <= 40
        shown = "one of: " + ", ".join(map(repr, different)) if few else f"such as {values[0][:60]!r}"
        return f"{_quoted(column)} text -- {shown}"

    def _open(self, caller, allow):
        db = sqlite3.connect(":memory:", isolation_level=None)
        for table, columns, rows in self._visible(caller, allow):
            db.execute(f"create table {_quoted(table)} ({', '.join(map(_quoted, columns))})")
            db.execute("begin")
            db.executemany(f"insert into {_quoted(table)} values ({', '.join('?' * len(columns))})", rows)  # noqa: S608 - quoted
            db.execute("commit")
        for name, how in (("sum", _Sum), ("avg", _Average), ("total", _Sum)):
            db.create_window_function(name, 1, how)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LONGEST_VALUE)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, LONGEST_QUERY)
        db.set_authorizer(_may)
        return db

    def fetch(self, caller, text, allow):
        query = text.strip().rstrip(";").strip()
        db = self._open(caller, allow)
        try:
            end = time.monotonic() + self.seconds
            db.set_progress_handler(lambda: time.monotonic() > end, 10_000)
            found = db.execute(query)
            columns = [d[0] for d in found.description or ()]
            if not columns:
                raise SourceError("send one SELECT statement")
            if len(set(columns)) < len(columns):
                raise SourceError("give every result column its own name")
            rows, size, cut = [], 0, False
            for row in found:
                size += sum(len(str(v)) for v in row)
                if len(rows) == self.max_rows or size > self.max_bytes:
                    cut = True
                    break
                rows.append(dict(zip(columns, (v.hex() if isinstance(v, bytes) else v for v in row), strict=True)))
        except (sqlite3.Error, sqlite3.Warning, ValueError) as e:  # these tell only about the query and what is in view
            raise SourceError(self._explain(str(e))) from None
        finally:
            db.close()
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) or "(no rows)"
        body += "\n(more rows were left out)" if cut else ""
        own = self._own(caller, allow)
        if own is None:
            return [Item(f"{self.name}: {query}", body, rows, cut=cut)]
        return [Item(f"{self.name}, {self._part(own)}: {query}", f"{body}\n({self._part(own)}: say so in the answer)", rows, cut=cut)]

    def _explain(self, problem):
        if "interrupted" in problem:
            return f"this query was stopped: it may take at most {self.seconds} seconds"
        if "user-defined aggregate" in problem:
            return "sum and avg take only numbers, but this column holds texts: turn them into numbers first, and leave out what is none"
        if "not authorized" in problem or "prohibited" in problem:
            return "only a SELECT on the listed tables is possible here, without a recursive part"
        return f"the query was refused: {problem}"
