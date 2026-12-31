"""Claim 2: twenty questions over a database, documents, a web service, pictures and rules."""
from proofs.claude_cli import ClaudeCLI
from proofs.live import CHEAP, admin, ask_all, company_core
from proofs.questions import twenty
from proofs.report import report

qs = twenty(admin())
core = company_core(ClaudeCLI(CHEAP))
res = ask_all(core, [(q[0], q[2], q[3], q[4], q[5]) for q in qs])
ok = sum(r["ok"] for r in res)
mixed = sum(r["ok"] for r, q in zip(res, qs) if q[1] > 1)
wrong = [r for r in res if not r["ok"]]
silent = sum(r["status"] == "answered" for r in wrong)
cost, calls = sum(r["cost"] for r in res) / 20, sum(r["calls"] for r in res) / 20
report("2", ok >= 16 and mixed >= 6, f"{ok} of 20 right, {mixed} of 8 mixed; {silent} wrong answers given as if right; average ${cost:.4f}, {calls:.1f} model calls, {sum(r['seconds'] for r in res) / 20:.1f} s per question",
       wrong=wrong, runs=res, cost_per_request=cost)
for r in wrong: print("  ", r["id"], r["status"], "got", r["got"], "want", r["want"], r["reason"], r["steps"])
