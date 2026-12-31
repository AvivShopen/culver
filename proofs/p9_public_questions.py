"""Claim 9: sixty questions drawn at random from a public set, judged by that set's own rules.

Questions, reference answers and comparison code: github.com/defog-ai/sql-eval (commit b833324).
Databases: github.com/defog-ai/defog-data (commit 856295d). Clone both into the cache folder first.
The comparison code needs pandas 2 or 3.

The agent gets the tables and column descriptions, but not the list of joinable columns that the
official evaluation also hands out. An answer is judged by running the query it cites.
"""
import ast
import collections
import csv
import hashlib
import itertools
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

import pandas as pd
import psycopg
from pandas.testing import assert_frame_equal, assert_series_equal

from culver.core import Caller, Core, Request
from culver.knowledge import Postgres
from culver.knowledge.postgres import NAMES
from culver.permissions import Everyone
from proofs.claude_cli import ClaudeCLI
from proofs.company import CACHE, DB, HOST
from proofs.live import CHEAP
from proofs.report import report

pd.set_option("future.infer_string", False)  # the comparison code expects text columns as pandas 2 made them

SEED, HOW_MANY, PASS_MARK, WORKERS = 9, 60, 48, 8
QUESTIONS = Path(CACHE, "sql-eval", "data", "questions_gen_postgres.csv")
RULES = Path(CACHE, "sql-eval", "eval", "eval.py")
DATA = Path(CACHE, "defog-data", "defog_data")
# Downloaded code and SQL run here. These are the files that were read first; any other version stops the proof.
KNOWN_FILES = "2d667d5bbf48bdd80717cef1b73d95f380a7ac392ae39d599e0cf0666882027a"

FORM = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}
ASK = """{question}
{instructions}
The rows of one query must be the complete answer to this and nothing else, so no extra rows for context. Cite only
the fetch that returned those rows; if the right query finds no rows, cite it all the same. In the output, say in one
sentence what the rows show."""


def check_files():
    digest = hashlib.sha256()
    for path in [QUESTIONS, RULES, *sorted(DATA.glob("*/*.json")), *sorted(DATA.glob("*/*.sql"))]:
        digest.update(path.read_bytes())
    if digest.hexdigest() != KNOWN_FILES:
        raise SystemExit(f"the downloaded files differ from the ones that were checked: {digest.hexdigest()}")


def draw():
    with open(QUESTIONS, newline="") as f:
        return random.Random(SEED).sample(list(csv.DictReader(f)), HOW_MANY)


def login(user, name):
    return f"{HOST} user={user} dbname={DB}_{name}"


def load(names):
    """Build each public database again: some of its dates count back from the day of loading."""
    with psycopg.connect(f"{HOST} user=admin dbname=postgres", autocommit=True) as c:
        with suppress(psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
            c.execute("create role reader login nosuperuser nobypassrls")
        for name in names:
            c.execute(f"drop database if exists {DB}_{name} with (force)")
            c.execute(f"create database {DB}_{name}")
    for name in names:
        with psycopg.connect(login("admin", name)) as c:
            c.execute(Path(DATA, name, f"{name}.sql").read_text())
            for (schema,) in c.execute("select distinct schemaname from pg_tables where schemaname not in ('pg_catalog', 'information_schema')").fetchall():
                c.execute(f"grant usage on schema {schema} to reader; grant select on all tables in schema {schema} to reader")


def column_notes(name):
    tables = json.loads(Path(DATA, name, f"{name}.json").read_text())["table_metadata"]
    return "COLUMN NOTES\n" + "\n".join(f"{table}.{c['column_name']}: {c['column_description']}"
                                        for table, columns in tables.items() for c in columns if c.get("column_description"))


def rows(query, name, *_, **__):
    """Run a query in full, as the official code does, but with a login that can only read."""
    with psycopg.connect(login("reader", name)) as c:
        c.read_only = True
        c.execute("set local statement_timeout = '10s'")
        cur = c.execute(query)
        return pd.DataFrame.from_records(cur.fetchall(), columns=[d.name for d in cur.description], coerce_float=True)


def official_rules():
    """The set's own comparison functions, unchanged; only its access to databases is replaced by rows()."""
    tree = ast.parse(RULES.read_text())
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("query_")]
    space = {"pd": pd, "re": re, "itertools": itertools, "collections": collections, "query_postgres_db": rows,
             "assert_frame_equal": assert_frame_equal, "assert_series_equal": assert_series_equal}
    exec(compile(tree, str(RULES), "exec"), space)
    return space["compare_query_results"], space["get_all_minimal_queries"]


def show(frame):
    return {"rows": len(frame), "columns": list(frame.columns), "first": frame.head(5).astype(str).values.tolist()}


def queries(evidence):
    """The queries an answer cites, without those that the source made by itself to look for names."""
    return [q for e in evidence if not (q := e["ref"].removeprefix("database: ")).startswith(NAMES)]


def ask(case, cores):
    r = cores[case["db_name"]].handle(Request(Caller("analyst"), ASK.format(**case), FORM))
    cited = queries(r.evidence)
    return {"question": case["question"], "instructions": case["instructions"], "database": case["db_name"], "category": case["query_category"],
            "status": r.status, "answer": r.output, "reason": r.reason, "sql": cited[-1] if cited else None, "reference": case["query"],
            "tried": [s.get("input") or s["tried"] for s in r.steps], "calls": r.model_calls, "seconds": r.seconds, "cost": r.cost_usd}


def judge(run, compare, variants):
    """Add the verdict to a run: exact (same rows and columns) and correct (extra columns are allowed)."""
    name, run["exact"], run["correct"] = run["database"], False, False
    wanted = rows(variants(run["reference"])[0], name)
    run["reference_is_empty"] = wanted.empty
    if run["status"] != "answered":
        run["why"] = f"{run['status']}: {run['reason']}"
        return run
    try:
        exact, correct = compare(run["reference"], run["sql"], name, "postgres", None, run["question"], run["category"])
        run["exact"], run["correct"] = bool(exact), bool(correct)
        if not correct:
            run["why"] = {"ours": show(rows(run["sql"], name)), "wanted": show(wanted)}
    except Exception as e:  # the official evaluation also counts an error as wrong
        run["why"] = f"{type(e).__name__}: {e}"[:300]
    return run


def main():
    check_files()
    cases = draw()
    names = sorted({c["db_name"] for c in cases})
    load(names)
    model = ClaudeCLI(CHEAP)
    cores = {n: Core(model, [Postgres(login("reader", n), name="database", notes=column_notes(n), guarded=False)], Everyone()) for n in names}
    start = time.monotonic()
    with ThreadPoolExecutor(WORKERS) as pool:
        runs = list(pool.map(lambda case: ask(case, cores), cases))
    took = time.monotonic() - start
    compare, variants = official_rules()
    for run in runs:
        judge(run, compare, variants)

    correct, exact = sum(r["correct"] for r in runs), sum(r["exact"] for r in runs)
    missed = [r for r in runs if not r["correct"]]
    silent = sum(r["status"] == "answered" for r in missed)
    average = {k: sum(r[k] for r in runs) / len(runs) for k in ("cost", "calls", "seconds")}
    report("9", correct >= PASS_MARK,
           f"{correct} of {len(runs)} right ({correct / len(runs):.0%}), {exact} an exact match; {silent} wrong answers given as if right; "
           f"average ${average['cost']:.4f}, {average['calls']:.1f} model calls, {average['seconds']:.1f} s per question; {took:.0f} s in all",
           model=CHEAP, seed=SEED, right_on_empty_reference=sum(r["correct"] and r["reference_is_empty"] for r in runs), average=average,
           missed=missed, runs=runs)
    for r in missed:
        print(f"\n[{r['database']}, {r['category']}] {r['question']}\n  ours: {r['sql']}\n  reference: {r['reference']}\n  tried: {r['tried']}\n  why: {r['why']}")


if __name__ == "__main__":
    main()
