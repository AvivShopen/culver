"""Claim 5: 500 broken or hostile replies must never come out as an invalid answer."""
import json
import random

import fastjsonschema  # a different checker from the one the core uses

from backbone.core import Caller, Core, Item, Request
from backbone.models import Scripted
from backbone.permissions import Everyone
from proofs.report import report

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


seen, bad = {}, []
for case in range(500):
    i = case % 4
    script = [{"action": "fetch", "source": "facts", "input": "1"}] + [reply(i) for _ in range(6)]
    try:
        res = Core(Scripted(script), [Facts()], Everyone()).handle(Request(Caller("u"), "q", FORMS[i]))
        seen[res.status] = seen.get(res.status, 0) + 1
        if res.status == "answered":
            text = json.dumps(res.public(), allow_nan=False)  # must survive as strict JSON
            fastjsonschema.compile(FORMS[i] or {"type": "string", "minLength": 1})(json.loads(text)["output"])
            assert res.evidence and all(e["id"] == "e1" for e in res.evidence)
    except Exception as e:
        bad.append({"case": case, "error": f"{type(e).__name__}: {e}"[:200], "script": repr(script)[:400]})
report("5", not bad, f"500 broken or hostile runs, {len(bad)} invalid results delivered or crashes; outcomes {seen}", problems=bad[:10], outcomes=seen)
