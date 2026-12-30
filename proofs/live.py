"""Shared pieces for the proofs that use real models."""
from concurrent.futures import ThreadPoolExecutor

import psycopg

from backbone.core import Core, Limits, Request
from proofs.company import ADMIN, PEOPLE, RULES, permissions, sources
from proofs.questions import right

CHEAP = "claude-haiku-5-5"


def admin():
    return psycopg.connect(ADMIN)


def ask_all(core, cases, limits=None, workers=6):
    """cases: (id, caller, question, form, right answer)"""
    def go(case):
        cid, who, q, schema, want = case
        r = core.handle(Request(PEOPLE[who], q, schema, limits or Limits()))
        return {"id": cid, "ok": r.status == "answered" and right(r.output, want), "status": r.status, "got": r.output, "want": want, "reason": r.reason[:200],
                "calls": r.model_calls, "seconds": r.seconds, "cost": r.cost_usd, "steps": [(s.get("source"), (s.get("input") or s.get("problem", ""))[:300]) for s in r.steps]}
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(go, cases))


def company_core(model, eyes=None, rules=RULES, **kw):
    return Core(model, sources(eyes or model), permissions(), rules, **kw)
