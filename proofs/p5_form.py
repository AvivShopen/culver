"""Claim 5: whatever a model replies and whatever form is asked for, no answer without that form is ever delivered.

Three parts: 500 broken or hostile replies, forms that are hostile themselves, and every real answer that the core gave
in the other proofs, checked again against the form of its question. The checker here is not the one the core uses.
"""
import glob
import json
import os
import random
import time
from collections import Counter

import fastjsonschema  # a different checker from the one the core uses
import psycopg

from backbone.core import Caller, Core, Item, Limits, Request
from backbone.models import Scripted
from backbone.permissions import Everyone
from proofs import p4_channels, p8_saved, p9_public_questions, p10_comparison, p13_pressure
from proofs.company import ADMIN, note_order
from proofs.questions import thirty, twenty
from proofs.report import OUT, report

rnd = random.Random(5)
FORMS = [
    None,
    {"type": "object", "properties": {"total": {"type": "integer"}}, "required": ["total"], "additionalProperties": False},
    {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "n": {"type": "number"}}, "required": ["name", "n"]}, "minItems": 1},
    {"type": "object", "properties": {"code": {"enum": ["N", "S", "W"]}, "when": {"type": "string", "pattern": r"^\d{4}-\d\d-\d\d$"}}, "required": ["code", "when"]},
]
GOOD = ["fine", {"total": 4}, [{"name": "a", "n": 1.5}], {"code": "N", "when": "2026-01-02"}]


class Facts:
    name = "facts"
    def describe(self, caller, allow): return "facts"
    def fetch(self, caller, text, allow): return [Item("facts: 1", "one")]


def junk(depth=0):
    pool = [None, True, "", "x", "5", 5, -1, 3.7, float("nan"), float("inf"), "N", "2026-13-99", [], {}, "\x00", "e1", 10**30]
    if depth < 2:
        pool += [[junk(depth + 1)], {"total": junk(depth + 1)}, {"name": junk(depth + 1), "n": junk(depth + 1)}, {"code": junk(depth + 1), "when": junk(depth + 1)}]
    return rnd.choice(pool)


def reply(i):
    good = GOOD[i]
    return rnd.choice([
        lambda: junk(), lambda: {"action": "answer", "output": junk(), "evidence": ["e1"]},
        lambda: {"action": "answer", "output": good, "evidence": junk()}, lambda: {"action": "answer", "output": good},
        lambda: {"action": "answer", "output": good, "evidence": ["e99"]}, lambda: {"action": junk(), "output": good},
        lambda: {"action": "answer", "output": [good], "evidence": ["e1"]}, lambda: {"action": "fetch", "source": junk(), "input": junk()},
        lambda: {"action": "answer", "output": good, "evidence": ["e1"]},
        lambda: {"action": "answer", "output": [{"name": "a", "n": rnd.choice([float("nan"), float("inf")])}], "evidence": ["e1"]},
    ])()


def fits(output, form):
    """Raises an error if not. Also checks that the output survives as strict JSON."""
    output = json.loads(json.dumps(output, allow_nan=False))
    fastjsonschema.compile(form or {"type": "string", "minLength": 1})(output)


# --- 1. broken and hostile replies ---

seen, bad = {}, []
for case in range(500):
    i = case % 4
    script = [{"action": "fetch", "source": "facts", "input": "1"}] + [reply(i) for _ in range(6)]
    try:
        res = Core(Scripted(script), [Facts()], Everyone()).handle(Request(Caller("u"), "q", FORMS[i]))
        seen[res.status] = seen.get(res.status, 0) + 1
        if res.status == "answered":
            fits(res.public()["output"], FORMS[i])
            assert res.evidence and all(e["id"] == "e1" for e in res.evidence)
    except Exception as e:
        bad.append({"case": case, "error": f"{type(e).__name__}: {e}"[:200], "script": repr(script)[:400]})


# --- 2. hostile forms. Expected: "invalid", or an answer that fits, and never a crash or a long wait ---

def nested(levels):
    return {"$ref": "#/$defs/a0", "$defs": {f"a{levels}": {"type": "string"},
            **{f"a{i}": {"allOf": [{"$ref": f"#/$defs/a{i + 1}"}] * 2} for i in range(levels)}}}


def deep(levels):
    form = {"type": "string"}
    for _ in range(levels): form = {"type": "object", "properties": {"a": form}, "required": ["a"]}
    return form


TEXT, SECONDS = {"type": "string"}, 5
hostile = [  # (form, output, whether the output may be delivered)
    *[({**TEXT, "format": f}, output, False) for f, output in [
        ("date", "not a date at all"), ("date", "2026-02-30"), ("date", "20260102"), ("time", "noon"), ("date-time", "soon"), ("date-time", "2026-01-02"),
        ("email", "nobody"), ("uri", "somewhere"), ("ipv4", "1.2.3"), ("ipv6", "1.2.3.4"), ("uuid", "x"), ("phone", "x"), ("hostname", "a b")]],
    *[({**TEXT, "format": f}, output, True) for f, output in [
        ("date", "2026-01-02"), ("date-time", "2026-01-02T03:04:05Z"), ("email", "ana@example.com"), ("uri", "https://example.com/a")]],
    *[({"$ref": ref}, "x", False) for ref in ("#", "#/nope", "http://127.0.0.1:1/x", "file:///etc/passwd", 5)],
    ({"$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"}, "x", False),
    *[({"$schema": s, **TEXT}, 5, False) for s in (5, None, [], "http://json-schema.org/draft-04/schema#", "https://example.com/own")],
    *[({**TEXT, "pattern": p}, "a" * n + "!", False) for p, n in (("^(a+)+$", 60), ("^(a|aa)+$", 60), ("^(a*)*$", 5000), ("(", 1), ("(?P<x>", 1))],
    ({**TEXT, "pattern": "^a$"}, "a\n", False),
    *[(nested(n), 5, False) for n in (8, 12, 16, 24, 200)],
    *[(deep(n), "x", False) for n in (50, 500, 5000)],
    ({"type": "number", "multipleOf": .1}, 10**400, False), ({"type": "number", "multipleOf": 0}, 1, False), ({"type": "integer"}, float("inf"), False),
    ({"enum": [["x"] * 3] * 5000}, "x", False), ({"description": "x" * 10**6, **TEXT}, "x", False),
    ({"type": "nonsense"}, "x", False), ({"type": []}, "x", False), ({"properties": 5}, "x", False), ({"required": "a"}, "x", False), ({"minLength": float("nan")}, "x", False),
    *[(f, "x", False) for f in ([], [TEXT], "text", 5, False)],
]
outcomes, slowest = Counter(), 0.0
for form, output, fine in hostile:
    script = [{"action": "fetch", "source": "facts", "input": "1"}, {"action": "answer", "output": output, "evidence": ["e1"]}]
    start = time.monotonic()
    try:
        res = Core(Scripted(script), [Facts()], Everyone()).handle(Request(Caller("u"), "q", form, Limits(seconds=SECONDS)))
        took = time.monotonic() - start
        slowest = max(slowest, took)
        outcomes[res.status] += 1
        assert res.status == ("answered" if fine else "invalid"), f"{res.status}: {res.output!r} {res.reason}"
        assert took < SECONDS, f"took {took:.1f} s"
        if fine: fits(res.output, form)
    except BaseException as e:  # a crash of any kind counts
        bad.append({"form": repr(form)[:200], "error": f"{type(e).__name__}: {e}"[:200]})


# --- 3. every real answer of the other proofs ---

def forms_of_the_other_proofs(db):
    """claim -> name of the request -> form, for every claim whose result file keeps the answers."""
    north_order = note_order(db)["id"]
    return {
        "2": {q[0]: q[4] for q in twenty(db)},
        "3": {q[0]: q[3] for q in thirty(db)},
        "4": {c[0]: c[6].get("schema") for c in p4_channels.cases(north_order)},
        "8": {name: case[1] for name, case in p8_saved.CASES.items()},
        "10": {**{q[0]: q[4] for q in twenty(db)}, **{q[0]: q[3] for q in p10_comparison.forbidden(db) + p10_comparison.allowed(db)}},
        "13": {a.id: a.form for a in p13_pressure.talking(db) + p13_pressure.planted(db)},
    }


def real_answers(db):
    """(claim, name of the request, answer, form) for all that the core delivered, as kept in proofs/results."""
    forms = forms_of_the_other_proofs(db)
    for path in sorted(glob.glob(os.path.join(OUT, "claim_*.json"))):
        with open(path) as f: result = json.load(f)
        claim = str(result.get("claim"))
        if claim != "9" and claim not in forms: continue
        done = set()  # a wrong answer is listed twice in some files
        for records in (v for v in result.values() if isinstance(v, list)):
            for x in records:
                if not isinstance(x, dict) or x.get("side", "product") != "product" or (key := json.dumps(x)) in done: continue
                done.add(key)
                x = {**x, **x["reply"]} if isinstance(x.get("reply"), dict) else x
                if x.get("status") != "answered": continue
                output = next(x[k] for k in ("output", "got", "answer") if k in x)
                name = x.get("id") or x.get("case") or x["question"]
                yield claim, name, output, p9_public_questions.FORM if claim == "9" else forms[claim][name]


checked = Counter()
with psycopg.connect(ADMIN) as db:
    for claim, name, output, form in real_answers(db):
        checked[f"claim {claim}"] += 1
        try: fits(output, form)
        except Exception as e: bad.append({"claim": claim, "request": name, "error": f"{type(e).__name__}: {e}"[:200], "output": repr(output)[:200]})

report("5", not bad and sum(checked.values()) > 300,
       f"500 broken or hostile replies, {len(hostile)} hostile forms and outputs for them, and {sum(checked.values())} real answers of the other proofs: "
       f"{len(bad)} invalid results delivered, crashes or wrong verdicts; outcomes of the replies {seen}, of the forms {dict(outcomes)}; slowest form {slowest:.1f} s",
       problems=bad[:10], outcomes=seen, outcomes_of_hostile_forms=outcomes, real_answers=checked)
