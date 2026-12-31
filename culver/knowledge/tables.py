"""Tables, such as those from CSV files, answered with SQL and without a database server."""
import json
import logging
import os
import pickle
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import NamedTuple

from ..core import Item, SourceError

logger = logging.getLogger(__name__)
QUERY = Path(__file__).with_name("_query.py")
START = 2  # seconds that a process may take on top of its query, to begin and to load the tables
_slots = threading.BoundedSemaphore(os.cpu_count() or 2)

POINT = re.compile(r"-?(0|[1-9]\d{0,17})(\.\d+)?|-?[1-9]\d{0,2}(,\d{3}){1,5}(\.\d+)?")  # 1200.50 or 1,200.50; "007" is a code
COMMA = re.compile(r"-?(0|[1-9]\d{0,17})(,\d+)?|-?[1-9]\d{0,2}(\.\d{3}){1,5}(,\d+)?")  # 1200,50 or 1.200,50


class Table(NamedTuple):
    columns: list
    rows: list  # of tuples; texts are read as numbers where a whole column holds nothing else
    # of the file it came from; one with commas between its fields writes 1.5 and not 1,5. None: the numbers are numbers already
    separator: str | None = ","


# --- numbers ---

def _by_point(text):
    return _value(text.replace(",", "")) if POINT.fullmatch(text) else None


def _by_comma(text):
    return _value(text.replace(".", "").replace(",", ".")) if COMMA.fullmatch(text) else None


def _value(text):
    return float(text) if "." in text else int(text)


def _reading(texts, separator):
    """How the numbers in a column are written, or None if nobody can tell: 1.250 is a thousand in one country and a bit
    more than one in another. A guess would be wrong by a factor of 1000 without anybody noticing."""
    point, comma = ([how(t) for t in texts] for how in (_by_point, _by_comma))
    only_point = sum(p is not None and c is None for p, c in zip(point, comma, strict=True))
    only_comma = sum(c is not None and p is None for p, c in zip(point, comma, strict=True))
    if only_point or only_comma:
        return _by_point if only_point >= only_comma else _by_comma
    return _by_point if separator == "," or point == comma else None


def read_columns(table):
    """(columns, rows, remarks) with numbers in place of texts. remarks: column -> what somebody who asks has to know.

    A column becomes numbers only if every value in it is one and nothing is lost by it. If most are, it stays as written
    and gets a second column beside it, "price_number", with nothing where there is no number."""
    columns, data, remarks = [], [], {}
    for name, values in zip(table.columns, zip(*table.rows, strict=True) if table.rows else [()] * len(table.columns), strict=True):
        columns.append(name)
        data.append(values)
        texts = [v for v in values if v is not None]
        if table.separator is None or not texts or not all(isinstance(t, str) for t in texts):
            continue
        how = _reading(texts, table.separator)
        if not how:
            if any(_by_point(t) is not None for t in texts):
                remarks[name] = "it is unclear whether 1.250 and 1,250 mean a thousand or about one here, so do not calculate with it"
            continue
        numbers = [None if v is None else how(v) for v in values]
        good = [n for n in numbers if n is not None]
        if any(isinstance(n, float) for n in good):  # or 3 / 2 would be 1 in a column that also holds 2.5
            numbers = [None if n is None else float(n) for n in numbers]
        if len(good) == len(texts) and len(set(good)) == len(set(texts)):
            data[-1] = numbers
        elif len(good) * 2 >= len(texts):
            beside = f"{name}_number"
            if beside.lower() not in {c.lower() for c in table.columns}:
                odd = next((t for t in texts if how(t) is None), None)
                remarks[name] = f'to calculate, compare or sort, use "{beside}"'
                if odd:
                    remarks[name] += f"; it is empty for texts such as {odd[:40]!r}"
                columns.append(beside)
                data.append(numbers)
    return columns, list(zip(*data, strict=True)) if table.rows else [], remarks


# --- the source ---

def _quoted(name):
    return '"' + name.replace('"', '""') + '"'


def _values_of(claim):
    """The values of a claim as texts: a person can belong to one shop or to several."""
    values = claim if isinstance(claim, list | tuple | set | frozenset) else [claim]
    return frozenset(str(v) for v in values if v not in (None, ""))


class _View(NamedTuple):
    """What some people may see: the description, and the tables ready to be sent to a query."""
    about: str
    packed: bytes


class Tables:
    """tables: name -> Table, or just (columns, rows). folder.read_tables makes them from CSV files.

    Every question gets a fresh database in memory that holds only what this person may see, in a process of its own. So
    there is nothing hidden in it that a clever query could find, not even from how a column was read. For more than some
    hundred thousand rows, use PostgreSQL.

    own_rows: (column, claim). A person then sees only rows whose column holds the same text as their claim, such as
    ("shop", "shop"). Whoever may "read_all" of this source sees every row. Without the claim they see none.
    Evidence from such a part says so, because "we took 19,000 euros" is wrong if it was only one of two shops, and a model
    does not always think of mentioning it.
    """

    def __init__(self, tables, name="tables", own_rows=None, max_rows=200, seconds=5, max_bytes=200_000):
        self.tables, self.name, self.own_rows = {t: Table(*table) for t, table in tables.items()}, name, own_rows
        self.max_rows, self.seconds, self.max_bytes = max_rows, seconds, max_bytes
        self.views = {}
        for table, content in self.tables.items():
            if own_rows is not None and own_rows[0] not in content.columns:  # or everybody would see all of it
                raise ValueError(f"the table {table!r} has no column {own_rows[0]!r}, so nobody could say whose rows are whose")
            for column, remark in read_columns(content)[2].items():
                logger.warning("table %s, column %s stays a text: %s", table, column, remark)
        try:
            self._ask(self._view(tuple(self.tables), None), "select 1 as ready")  # a table that cannot be loaded is named now
        except SourceError as e:
            raise ValueError(f"these tables cannot be used: {e}") from None

    def _own(self, caller, allow):
        """The values that this person's rows must have, or None if they may see every row."""
        if self.own_rows is None or allow("read_all", {"type": "source", "id": self.name}):
            return None
        return _values_of(caller.claims.get(self.own_rows[1]))

    def _part(self, own):
        return f"only {self.own_rows[0]} {' or '.join(sorted(own)) or '(none)'}"

    def _view_of(self, caller, allow):
        return self._view(tuple(t for t in self.tables if allow("read", {"type": "table", "id": t})), self._own(caller, allow))

    def _view(self, names, own):
        """Rows are chosen before anything else happens to them, so not even the kind of a column tells about hidden ones."""
        if (names, own) not in self.views:
            tables, about = {}, []
            for name in names:
                table = self.tables[name]
                if own is not None:
                    at = table.columns.index(self.own_rows[0])
                    table = table._replace(rows=[r for r in table.rows if r[at] is not None and str(r[at]) in own])
                columns, rows, remarks = read_columns(table)
                tables[name] = columns, rows
                remark = lambda c, i, table=table, remarks=remarks: remarks.get(c) or self._mixed(table, c, i)
                lines = [self._about(c, [r[i] for r in rows[:500]], remark(c, i)) for i, c in enumerate(columns)]
                about.append(f"{_quoted(name)}(\n  " + ",\n  ".join(lines) + ")")
            if len(self.views) >= 50:
                self.views.clear()
            self.views[names, own] = _View("\n".join(about) or "(there is no table that this person may see)", pickle.dumps(tables))
        return self.views[names, own]

    @staticmethod
    def _mixed(table, column, i):
        """SQLite takes a text in a column of numbers, and then counts it as greater than any number."""
        if table.separator is not None or isinstance(next((r[i] for r in table.rows if r[i] is not None), ""), str):
            return None
        odd = next((r[i] for r in table.rows if isinstance(r[i], str)), None)
        if odd is None:
            return None
        return f"some rows hold a text such as {odd[:40]!r} instead: leave them out with typeof({_quoted(column)}) <> 'text'"

    @staticmethod
    def _about(column, values, remark):
        """A column with its kind, and how its values are written: without it, a model has to guess whether a region is
        called S or south, or how a date is written, and a wrong guess finds nothing."""
        values = [v for v in values if v is not None]
        if not values or not isinstance(values[0], str):
            kind = ("empty" if not values else "blob" if isinstance(values[0], bytes) else
                    "real" if any(isinstance(v, float) for v in values) else "integer")
            return f"{_quoted(column)} {kind}" + (f" -- {remark}" if remark else "")
        different = sorted(set(map(str, values)))
        few = len(different) <= 12 and max(map(len, different)) <= 40
        shown = "one of: " + ", ".join(map(repr, different)) if few else f"such as {values[0][:60]!r}"
        return f"{_quoted(column)} text -- {shown}" + (f"; {remark}" if remark else "")

    def describe(self, caller, allow):
        own = self._own(caller, allow)
        return "\n".join([
            f"Tables, asked with SQL as SQLite understands it. Input: one SELECT statement. At most {self.max_rows} rows come back.",
            "Let one statement find the rows and do all the counting, ranking and arithmetic on them. Round only if asked to.",
            "Only a short sum with a few numbers that you already have is yours to do: never send a statement just to calculate.",
            "Dividing two whole numbers drops the rest, so write 1.0 * a / b.",
            "Join the tables you need, so that one statement brings every column you need.",
            "Give one row for each thing asked about, never a list packed into one row.",
            *([f"This person sees only a part: {self._part(own)}. Whenever you answer from it, name this part in the answer."]
              if own is not None else []),
            self._view_of(caller, allow).about])

    def _ask(self, view, query):
        asked = {"query": query, "seconds": self.seconds, "max_rows": self.max_rows, "max_bytes": self.max_bytes}
        with _slots:
            try:
                done = subprocess.run([sys.executable, "-I", str(QUERY)], input=json.dumps(asked).encode() + b"\n" + view.packed,
                                      capture_output=True, timeout=self.seconds + START)
            except subprocess.TimeoutExpired:  # it has been killed
                raise SourceError(self._explain("interrupted")) from None
        if not done.stdout:
            logger.error("source %s: a query ended without a reply (%s): %s", self.name, done.returncode, done.stderr.decode()[-500:])
            raise SourceError("this query needs too much time or memory")
        reply = json.loads(done.stdout)
        if "problem" in reply:
            raise SourceError(self._explain(reply["problem"]))
        return reply

    def fetch(self, caller, text, allow):
        query = text.strip().rstrip(";").strip()
        found = self._ask(self._view_of(caller, allow), query)
        rows = [dict(zip(found["columns"], r, strict=True)) for r in found["rows"]]
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) or "(no rows)"
        body += "\n(more rows were left out)" if found["cut"] else ""
        if found["unread"]:  # or a model that forgot to read the complaint says that there was none
            body += f"\n(not read: {', '.join(found['unread'])}. Never say or assume anything about these. If one can matter, read it.)"
        own = self._own(caller, allow)
        if own is None:
            return [Item(f"{self.name}: {query}", body, rows, cut=found["cut"])]
        part = self._part(own)
        return [Item(f"{self.name}, {part}: {query}", f"{body}\n({part}: say so in the answer)", rows, cut=found["cut"])]

    def _explain(self, problem):
        if "interrupted" in problem:
            return f"this query was stopped: it may take at most {self.seconds} seconds"
        if "user-defined aggregate" in problem:
            return ("sum and avg take only numbers, but this column holds texts. If there is a column of the same name that ends in "
                    "_number, use that one")
        if "not authorized" in problem or "prohibited" in problem:
            return "only a SELECT on the listed tables is possible here, without a recursive part"
        return problem if problem.startswith(("send ", "give ", "this ")) else f"the query was refused: {problem}"
