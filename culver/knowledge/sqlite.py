"""A SQLite file, such as the one behind a small app."""
import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from ..core import SourceError
from .tables import Table, Tables

logger = logging.getLogger(__name__)
BROKEN = sqlite3.Error, ValueError, OSError


class SQLite:
    """tables: the ones that may be asked about. Nothing else in the file is ever read, so a table with logins stays out of
    reach because nobody named it, and not because somebody remembered to hide it.

    The tables are read when Culver starts and again whenever the file has changed, so an answer rests on the data of now.
    While the file cannot be read, such as when it is locked, this source says so and the others go on.
    own_rows and the limits are those of Tables, and so is the size it is made for: some hundred thousand rows."""

    def __init__(self, path, tables, name="database", **options):
        if isinstance(tables, str) or not tables:
            raise ValueError('name the tables that may be asked about, such as tables=["orders"]')
        self.path, self.names, self.name, self.options = Path(path), tuple(tables), name, options
        if not self.path.is_file():  # SQLite would report no more than "unable to open"
            raise ValueError(f"there is no file {self.path}")
        self._lock = threading.Lock()
        self._watch, self._file, self._version, self._tables = None, None, None, None
        self._now()

    def _open(self):
        return sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False, timeout=1)

    def _read(self):
        found = {}
        with closing(self._open()) as db:
            db.text_factory = lambda raw: raw.decode("utf-8", "replace")
            db.execute("begin")  # all tables as they were at one moment
            for name in self.names:
                quoted = '"' + name.replace('"', '""') + '"'
                try:
                    rows = db.execute(f"select * from {quoted}")  # noqa: S608 - quoted
                except sqlite3.OperationalError as e:
                    raise ValueError(f"{self.path}: {e}") from None
                found[name] = Table([d[0] for d in rows.description], rows.fetchall(), None)
        return Tables(found, self.name, **self.options)

    def _now(self):
        """The tables as they are now. Whoever is still answering from older ones keeps those to the end."""
        with self._lock:
            file = self.path.stat()
            if self._file != (file.st_dev, file.st_ino):  # the first time, or another file has taken its place
                # stays open, because only an open connection can tell whether others have written
                self._watch, self._file, self._version = self._open(), (file.st_dev, file.st_ino), None
            version = self._watch.execute("pragma data_version").fetchone()[0]
            if version != self._version:
                self._tables, self._version = self._read(), version
            return self._tables

    def describe(self, caller, allow):
        try:
            return self._now().describe(caller, allow)
        except BROKEN:  # the details can hold what this person may not see
            logger.exception("source %s cannot be read", self.name)
            return "This database cannot be read right now."

    def fetch(self, caller, text, allow):
        try:
            tables = self._now()
        except BROKEN:
            logger.exception("source %s cannot be read", self.name)
            raise SourceError("this database cannot be read right now") from None
        return tables.fetch(caller, text, allow)
