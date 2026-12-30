"""Claim 3: rules that are always included, against rules the model has to look up."""
from backbone.core import Core
from backbone.knowledge import Documents
from backbone.permissions import RuleFile
from proofs.claude_cli import ClaudeCLI
from proofs.company import DOCS, GRANTS, RULES, sources
from proofs.live import CHEAP, admin, ask_all, company_core
from proofs.questions import thirty
from proofs.report import report

db, m = admin(), ClaudeCLI(CHEAP)
cases = [(c[0], c[1], c[2], c[3], c[4]) for c in thirty(db)]
always = ask_all(company_core(m), cases, workers=8)


class Handbook(Documents):  # the same five rules as a searchable document, with a fair hint that it exists
    def describe(self, caller, allow):
        return "Company documents, including our reporting rules. Input: search words. The best matching documents come back in full."


docs = Handbook(DOCS + [{"id": "rules", "title": "Reporting rules", "text": " ".join(RULES)}])
src = [docs if s.name == "documents" else s for s in sources(m)]
grants = GRANTS + [{"groups": ["everyone"], "action": "read", "type": "document", "ids": ["rules"]}]
lookup = ask_all(Core(m, src, RuleFile(grants)), cases, workers=8)
a, b = sum(r["ok"] for r in always), sum(r["ok"] for r in lookup)
looked = sum(any("documents" == s[0] for s in r["steps"]) for r in lookup)
report("3", a >= 28.5, f"always included: {a} of 30 right; looked up: {b} of 30 right (it searched the documents in {looked} of 30)", always_wrong=[r for r in always if not r["ok"]], lookup_wrong=[r for r in lookup if not r["ok"]],
       cost_per_request=sum(r["cost"] for r in always) / 30)
for r in always:
    if not r["ok"]: print("  ", r["id"], r["status"], "got", r["got"], "want", r["want"], r["reason"], r["steps"][-1:])
