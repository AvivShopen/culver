"""Remembering runs, so they can resume, and saving good answers, so they repeat without a model."""
import json
import uuid

import jsonschema
import psycopg

from .core import Result, SourceError

TABLES = """
create schema if not exists backbone;
create table if not exists backbone.runs (id text primary key, caller text, question text, status text default 'running', result jsonb);
create table if not exists backbone.steps (run_id text references backbone.runs, n int, step jsonb, primary key (run_id, n));
create table if not exists backbone.saved (name text primary key, source text, input text, form jsonb, shape text, approved_by text);
"""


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
        if result.status != "answered":
            raise ValueError("only a finished answer can be saved")
        shapes = ["rows", "row"] + (list(result.output) if isinstance(result.output, dict) and len(result.output) == 1 else [])
        for step in reversed(result.steps):
            for item in step.get("items", []):
                for shape in shapes:
                    if item["rows"] and self._shape(item["rows"], shape) == result.output:
                        self.db.execute("insert into backbone.saved values (%s, %s, %s, %s, %s, %s)",
                                        [name, step["source"], step["input"], json.dumps(schema), shape, approved_by])
                        return
        raise ValueError("this answer is not the direct result of one fetch, so it cannot be repeated without a model")

    def run(self, name, caller):
        row = self.db.execute("select source, input, form, shape from backbone.saved where name = %s", [name]).fetchone()
        if not row:
            return Result("invalid", reason="no saved answer with that name")
        source, text, schema, shape = row
        allow = lambda action, resource: self.core.permissions.allowed(caller, action, resource)
        if not allow("use", {"type": "source", "id": source}):
            return Result("refused", reason="you may not use this source")
        try:
            item = self.core.sources[source].fetch(caller, text, allow)[0]
        except SourceError as e:
            return Result("invalid", reason=str(e))
        out = self._shape(item.rows, shape)
        try:
            jsonschema.validate(out, schema)
        except jsonschema.ValidationError as e:
            return Result("invalid", reason=f"the data no longer fits the saved form: {e.message}")
        return Result("answered", output=out, evidence=[{"id": "e1", "ref": item.ref, "digest": item.digest}])
