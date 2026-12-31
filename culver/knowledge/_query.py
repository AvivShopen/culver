"""Runs one SQL query on tables that it is given, in a process of its own. Used by tables.py, never imported.

SQLite can stop a query only between two steps, and a single step can be made to take minutes or gigabytes. A process has
a limit that the system enforces, and it can be killed. It gets only what the asker may see, so there is nothing else
here to find. Reads a line of JSON and then the pickled tables; writes {"columns", "rows", "cut", "unread"} or {"problem"}.
"""
import json
import math
import pickle
import sqlite3
import sys
import time
from decimal import Decimal

READING = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
LONGEST_VALUE = 1_000_000  # bytes
LONGEST_QUERY = 20_000
WIDEST_RESULT = 100  # columns
COUNTING = {"count", "sum", "avg", "total", "min", "max", "group_concat", "string_agg"}
MEMORY, DISK = 1 << 30, 100 << 20  # bytes; the system of a Mac does not enforce the first


class Sum:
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


class Average(Sum):
    def value(self):
        return float(self.total / self.count) if self.count else None


class Watch:
    """What a query may do: read the tables that are there, and nothing else. It also notes what the query reads."""

    def __init__(self, tables):
        self.tables, self.read, self.counts = tables, {}, False

    def __call__(self, action, first, second, *_):
        if action == sqlite3.SQLITE_READ and first in self.tables:
            self.read.setdefault(first, set()).add(second)
        self.counts |= action == sqlite3.SQLITE_FUNCTION and second.lower() in COUNTING
        allowed = action in READING and second != "load_extension"
        return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY

    def unread(self):
        """The columns of the tables it used that it never looked at. Nobody misses them in a sum."""
        return [] if self.counts else [f"{t}.{c}" for t, read in self.read.items() for c in self.tables[t][0] if c not in read]


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def limit_this_process(seconds):
    import resource

    for what, most in ((resource.RLIMIT_AS, MEMORY), (resource.RLIMIT_FSIZE, DISK), (resource.RLIMIT_CPU, int(seconds) + 2)):
        try:
            resource.setrlimit(what, (most, most))
        except (ValueError, OSError):  # not on this system; the time limit still holds, because the caller kills this process
            pass


def database(tables):
    db = sqlite3.connect(":memory:", isolation_level=None)
    for table, (columns, rows) in tables.items():
        db.execute(f"create table {quoted(table)} ({', '.join(map(quoted, columns))})")
        db.execute("begin")
        db.executemany(f"insert into {quoted(table)} values ({', '.join('?' * len(columns))})", rows)  # noqa: S608 - quoted
        db.execute("commit")
    for name, how in (("sum", Sum), ("avg", Average), ("total", Sum)):
        db.create_window_function(name, 1, how)
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LONGEST_VALUE)
    db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, LONGEST_QUERY)
    db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, max([WIDEST_RESULT, *(len(columns) for columns, _ in tables.values())]))
    watch = Watch(tables)
    db.set_authorizer(watch)
    return db, watch


def plain(value):
    if isinstance(value, bytes):
        return value.hex()
    return str(value) if isinstance(value, float) and not math.isfinite(value) else value


def run(db, watch, query, seconds, max_rows, max_bytes):
    end = time.monotonic() + seconds
    db.set_progress_handler(lambda: time.monotonic() > end, 10_000)
    found = db.execute(query)
    columns = [d[0] for d in found.description or ()]
    if not columns:
        return {"problem": "send one SELECT statement"}
    if len(set(columns)) < len(columns):
        return {"problem": "give every result column its own name"}
    rows, size = [], 0
    for row in found:
        size += sum(len(str(v)) for v in row)
        if size > max_bytes and not rows:
            return {"problem": "this row is too big: ask for fewer columns or shorter values"}
        if len(rows) == max_rows or size > max_bytes:
            return {"columns": columns, "rows": rows, "cut": True, "unread": []}
        rows.append([plain(v) for v in row])
    return {"columns": columns, "rows": rows, "cut": False, "unread": watch.unread() if len(rows) == 1 else []}


def main():
    asked = json.loads(sys.stdin.buffer.readline())
    limit_this_process(asked["seconds"])
    try:
        reply = run(*database(pickle.load(sys.stdin.buffer)), **asked)  # noqa: S301 - it comes from tables.py
    except MemoryError:
        reply = {"problem": "this query needs too much memory"}
    except (sqlite3.Error, sqlite3.Warning, ValueError, OverflowError) as e:  # tells only about the query and what is in view
        reply = {"problem": str(e)}
    sys.stdout.write(json.dumps(reply))


if __name__ == "__main__":
    main()
