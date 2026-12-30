"""Remembering runs, so they can resume, and saving good answers, so they repeat without a model."""
import hashlib
import json
import logging
import math
import threading
import uuid

import psycopg

from .budget import Stop
from .core import Result, SourceError, tells, today
from .forms import BadForm, check_form, misfit
from .repeat import origin, shaped

logger = logging.getLogger(__name__)

TABLES = """
select pg_advisory_xact_lock(hashtext('backbone.tables')); -- servers that start together take turns
create schema if not exists backbone;
create table if not exists backbone.runs (id text primary key, caller text, question text, status text default 'running', result jsonb);
alter table backbone.runs add column if not exists claims jsonb, add column if not exists attempt int not null default 1;
create table if not exists backbone.attempts
    (run_id text references backbone.runs, n int, spent float8, seconds float8, primary key (run_id, n));
create table if not exists backbone.steps (run_id text references backbone.runs, n int, step jsonb, primary key (run_id, n));
create table if not exists backbone.saved (name text primary key, source text, input text, form jsonb, shape text, approved_by text);
alter table backbone.saved add column if not exists rules text;
"""
UNFINISHED = ["running", "limit", "model_error"]


class Database:
    """One connection that many threads share. It is made again when it was lost."""

    def __init__(self, dsn):
        self.dsn, self.connection, self.lock = dsn, None, threading.Lock()
        self.execute(TABLES)

    def execute(self, query, args=None):
        """Every statement must be safe to send twice: a connection can break after the database did its work."""
        with self.lock:
            for last in (False, True):
                try:
                    if self.connection is None or self.connection.closed:
                        self.connection = psycopg.connect(self.dsn, autocommit=True, connect_timeout=5, tcp_user_timeout=5000)
                        self.connection.execute("set statement_timeout = '5s'")
                    return self.connection.execute(query, args)
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    if last or not (self.connection and self.connection.closed):
                        raise


def _storable(value):
    """The same value without what PostgreSQL cannot store: the character NUL, half an emoji, and numbers that are none."""
    if isinstance(value, str):
        return value.replace("\0", "\ufffd").encode("utf-8", "replace").decode()
    if isinstance(value, dict):
        return {_storable(str(k)): _storable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_storable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value if value is None or isinstance(value, int | float) else _storable(str(value))


class Store:
    def __init__(self, dsn):
        self.db = Database(dsn)

    def open(self, run_id, req):
        """Start a run, or go on with one. Only the same person, with the same claims, can go on with a run."""
        who = (_storable(req.caller.id), _storable(req.caller.claims), _storable(req.question))
        if run_id is None:
            run_id = uuid.uuid4().hex
            self.db.execute("insert into backbone.runs (id, caller, claims, question) values (%s, %s, %s, %s) on conflict (id) do nothing",
                            [run_id, who[0], json.dumps(who[1]), who[2]])
            return Attempt(self.db, run_id, 1)
        run_id = _storable(str(run_id))
        if self.db.execute("select caller, claims, question from backbone.runs where id = %s", [run_id]).fetchone() != who:
            raise PermissionError("this run belongs to a different caller or question, or what is known about the caller has changed")
        taken = self.db.execute("update backbone.runs set attempt = attempt + 1, status = 'running' where id = %s and status = any(%s) "
                                "returning attempt", [run_id, UNFINISHED]).fetchone()
        if not taken:
            raise ValueError("this run is finished; ask again to get a new answer")
        return Attempt(self.db, run_id, taken[0])


class Attempt:
    """One go at a run. If the run is resumed while another attempt still works on it, the newest one goes on: from then on
    the older one can store nothing, except what a call that it had already started has cost."""

    def __init__(self, db, run_id, n):
        self.db, self.run_id, self.n = db, run_id, n
        self.steps, self.spent, self.seconds, self.mine = [], 0.0, 0.0, 0.0
        self.lock = threading.Lock()
        if n > 1:
            self.steps = [s for s, in db.execute("select step from backbone.steps where run_id = %s order by n", [run_id])]
            self.spent, self.seconds = db.execute("select coalesce(sum(spent), 0), coalesce(sum(seconds), 0) from backbone.attempts "
                                                  "where run_id = %s", [run_id]).fetchone()

    def _newest(self, written):
        if not written.rowcount:
            raise Stop("refused", "this run was resumed somewhere else and goes on there")

    def spend(self, dollars, seconds, settle=False):
        """Note what this attempt has spent, and how long the run has worked. Returns what all attempts have spent."""
        # "for share" makes a newer attempt wait until this is written, so that it knows about this money
        with self.lock:  # or an older total could be written over a newer one
            self.mine += dollars
            written = self.db.execute(
                "insert into backbone.attempts select id, %s, %s, %s from backbone.runs where id = %s and (attempt = %s or %s) for share "
                "on conflict (run_id, n) do update set spent = excluded.spent, seconds = excluded.seconds",
                [self.n, self.mine, max(seconds - self.seconds, 0.0), self.run_id, self.n, settle])
            if not written.rowcount:
                self.mine -= dollars  # the call will not be made
            self._newest(written)
            return self.db.execute("select sum(spent) from backbone.attempts where run_id = %s", [self.run_id]).fetchone()[0]

    def add(self, n, step, seconds):
        self.spend(0.0, seconds)
        self._newest(self.db.execute(
            "insert into backbone.steps select id, %s, %s from backbone.runs where id = %s and attempt = %s for share "
            "on conflict (run_id, n) do update set step = excluded.step", [n, json.dumps(_storable(step)), self.run_id, self.n]))

    def forget_after(self, n):
        self.db.execute("delete from backbone.steps s using backbone.runs r "
                        "where r.id = %s and r.attempt = %s and s.run_id = r.id and s.n > %s", [self.run_id, self.n, n])

    def close(self, result):
        self.spend(0.0, result.seconds, settle=True)  # time counts too when the last call failed and cost nothing
        self.db.execute("update backbone.runs set status = %s, result = %s where id = %s and attempt = %s",
                        [result.status, json.dumps(_storable(result.public())), self.run_id, self.n])


class Saved:
    """Approved answers. Running one fetches fresh data with the caller's own permissions. No model reads the rules when it
    runs, so an approval holds only as long as the rules stay as they were."""

    def __init__(self, core, dsn):
        self.core, self.db = core, Database(dsn)

    def _rules(self):
        return hashlib.sha256(json.dumps(self.core.rules).encode()).hexdigest()

    def save(self, name, result, schema, approved_by, replace=False):
        """Only an answer that is exactly what one fetch returned can be repeated faithfully."""
        if result.status != "answered" or not result.caller:
            raise ValueError("only a finished answer from the core can be saved")
        source, text, shape = origin(result.steps, result.output, result.caller, today())
        if schema is not None:
            check_form(schema)
        added = self.db.execute(
            "insert into backbone.saved (name, source, input, form, shape, approved_by, rules) values (%s, %s, %s, %s, %s, %s, %s) "
            "on conflict (name) do update set source = excluded.source, input = excluded.input, form = excluded.form, "
            "shape = excluded.shape, approved_by = excluded.approved_by, rules = excluded.rules where %s",
            [name, source, text, json.dumps(schema), shape, approved_by, self._rules(), replace]).rowcount
        if not added:
            raise ValueError("there is already a saved answer with that name")

    def run(self, name, caller):
        row = self.db.execute("select source, input, form, shape, rules from backbone.saved where name = %s", [_storable(name)]).fetchone()
        if not row:
            return Result("invalid", reason="no saved answer with that name")
        source, text, schema, shape, rules = row
        allow = lambda action, resource: self.core.permissions.allowed(caller, action, resource)
        if not allow("use", {"type": "source", "id": source}):
            return Result("refused", reason="you may not use this source")
        if source not in self.core.sources:
            return Result("invalid", reason=f"the source {source!r} of this saved answer is no longer connected")
        if rules != self._rules():
            return Result("invalid", reason="the rules have changed since this answer was approved, so it must be approved again")
        try:
            item, = self.core.sources[source].fetch(caller, text, allow)
        except (SourceError, ValueError):  # the details can name what is in the query, which this caller may not know
            logger.exception("the saved answer %r could not be fetched", name)
            return Result("invalid", reason="the source could not serve this saved answer")
        if item.cut:
            return Result("invalid", reason="the data has outgrown the row limit, so the answer would be incomplete")
        rows = item.rows or []
        if shape == "row" and len(rows) != 1:
            found = f"{len(rows)} rows" if rows else "no rows"
            return Result("invalid", reason=f"this answer is a single result, but there are {found} for you")
        out = shaped(rows, shape)
        try:
            problem = misfit(out, schema)
        except BadForm as e:
            problem = e
        if problem:
            return Result("invalid", reason=f"the data no longer fits: {problem}")
        # No model looks at a repeated answer, so the reader has to know what a zero can mean.
        empty = [c for c in (rows[0] if rows else ()) if not any(tells(r[c]) for r in rows)]
        note = f"{', '.join(empty)}: zero or empty throughout, which can also mean that you may not see the data behind it" if empty else ""
        # The query stays unsaid: it was written for the person who asked first, and can name what others may not see.
        evidence = [{"id": "e1", "ref": f"{source}: saved answer {name}", "digest": item.digest}]
        return Result("answered", output=out, reason=note, evidence=evidence)
