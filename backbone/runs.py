"""Remembering runs, so they can resume, and saving good answers, so they repeat without a model."""
import json
import re
import uuid

import psycopg
import referencing

from .core import Result, SourceError, misfit, today

TABLES = """
create schema if not exists backbone;
create table if not exists backbone.runs (id text primary key, caller text, question text, status text default 'running', result jsonb);
create table if not exists backbone.steps (run_id text references backbone.runs, n int, step jsonb, primary key (run_id, n));
create table if not exists backbone.saved (name text primary key, source text, input text, form jsonb, shape text, approved_by text);
"""


def _cut_off(content):
    """A source says so in its text when the row limit left some rows out."""
    return content.endswith("\n(more rows were left out)")


def _ordered(query):
    """Whether the query itself fixes the order of its rows. An ORDER BY inside brackets does not."""
    bare = re.sub(r"'[^']*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/", " ", query, flags=re.DOTALL)
    inner = 1
    while inner:
        bare, inner = re.subn(r"\([^()]*\)", " ", bare)
    return bool(re.search(r"\border\s+by\b", bare, re.IGNORECASE))


def _names_asker(query, caller):
    """The part of the asker's own identity that is written into the query, if any."""
    own = {caller.id.lower()}
    for claim in caller.claims.values():
        own |= {str(v).lower() for v in (claim if isinstance(claim, list | tuple) else [claim]) if v}
    return next((text for text in re.findall(r"'([^']*)'", query) if text.strip("%_ ").lower() in own), None)


class Store:
    def __init__(self, dsn):
        self.db = psycopg.connect(dsn, autocommit=True)
        self.db.execute(TABLES)

    def open(self, run_id, req):
        if run_id:
            row = self.db.execute("select caller, question from backbone.runs where id = %s", [run_id]).fetchone()
            if row != (req.caller.id, req.question):
                raise PermissionError("this run belongs to a different caller or question")
            steps = self.db.execute("select step from backbone.steps where run_id = %s order by n", [run_id]).fetchall()
            return run_id, [s[0] for s in steps]
        run_id = uuid.uuid4().hex
        self.db.execute("insert into backbone.runs (id, caller, question) values (%s, %s, %s)", [run_id, req.caller.id, req.question])
        return run_id, []

    def step(self, run_id, n, step):
        self.db.execute("insert into backbone.steps values (%s, %s, %s)", [run_id, n, json.dumps(step, default=str)])

    def close(self, run_id, res):
        self.db.execute("update backbone.runs set status = %s, result = %s where id = %s",
                        [res.status, json.dumps(res.public(), default=str), run_id])


class Saved:
    """Approved answers. Running one fetches fresh data with the caller's own permissions. No model."""

    def __init__(self, core, dsn):
        self.core, self.db = core, psycopg.connect(dsn, autocommit=True)
        self.db.execute(TABLES)

    @staticmethod
    def _shape(rows, shape):
        if shape == "rows":
            return rows
        if shape == "row":
            return rows[0] if len(rows) == 1 else None
        return {shape: rows}  # an object with one list in it

    def save(self, name, result, schema, approved_by):
        """Only an answer that is exactly what one fetch returned can be repeated faithfully."""
        if result.status != "answered" or not result.caller:
            raise ValueError("only a finished answer from the core can be saved")
        source, text, shape = self._origin(result)
        if shape != "row" and not _ordered(text):
            raise ValueError("the query does not fix the order of its rows (ORDER BY), so it may not repeat the same")
        if today() in text:
            raise ValueError("the query has today's date typed into it, so it would be wrong tomorrow")
        if mine := _names_asker(text, result.caller):
            raise ValueError(f"the query is limited to {mine!r}, which describes the person who asked, so it would be wrong for others")
        added = self.db.execute("insert into backbone.saved values (%s, %s, %s, %s, %s, %s) on conflict (name) do nothing",
                                [name, source, text, json.dumps(schema), shape, approved_by]).rowcount
        if not added:
            raise ValueError("there is already a saved answer with that name")

    def _origin(self, result):
        """The fetch whose rows are the answer, and how the rows were turned into it."""
        shapes = ["rows", "row"] + (list(result.output) if isinstance(result.output, dict) and len(result.output) == 1 else [])
        for step in reversed(result.steps):
            for item in step.get("items", []):
                for shape in shapes:
                    if item["rows"] and self._shape(item["rows"], shape) == result.output:
                        if _cut_off(item["content"]):
                            raise ValueError("the row limit left rows out of this answer, so it cannot be saved")
                        return step["source"], step["input"], shape
        raise ValueError("this answer is not the direct result of one fetch, so it cannot be repeated without a model")

    def run(self, name, caller):
        row = self.db.execute("select source, input, form, shape from backbone.saved where name = %s", [name]).fetchone()
        if not row:
            return Result("invalid", reason="no saved answer with that name")
        source, text, schema, shape = row
        allow = lambda action, resource: self.core.permissions.allowed(caller, action, resource)
        if not allow("use", {"type": "source", "id": source}):
            return Result("refused", reason="you may not use this source")
        if source not in self.core.sources:
            return Result("invalid", reason=f"the source {source!r} of this saved answer is no longer connected")
        try:
            item = self.core.sources[source].fetch(caller, text, allow)[0]
        except SourceError as e:
            return Result("invalid", reason=str(e))
        if _cut_off(item.content):
            return Result("invalid", reason="the data has outgrown the row limit, so the answer would be incomplete")
        if shape == "row" and len(item.rows) != 1:
            found = f"{len(item.rows)} rows" if item.rows else "no rows"
            return Result("invalid", reason=f"this answer is a single result, but there are {found} for you")
        out = self._shape(item.rows, shape)
        try:
            problem = misfit(out, schema)
        except referencing.exceptions.Unresolvable:
            problem = "the form refers to something outside itself"
        if problem:
            return Result("invalid", reason=f"the data no longer fits: {problem}")
        return Result("answered", output=out, evidence=[{"id": "e1", "ref": item.ref, "digest": item.digest}])
