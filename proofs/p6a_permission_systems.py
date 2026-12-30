"""Claim 6a: the same decisions from a settings file, OPA and OpenFGA (through the AuthZEN standard)."""
import itertools
import json
import subprocess
import tempfile
import time

import httpx

from backbone.core import Caller
from backbone.permissions import OPA, AuthZEN, RuleFile
from proofs.company import CACHE as C
from proofs.company import GRANTS, PEOPLE
from proofs.report import report

http = httpx.Client(trust_env=False, timeout=10)
tmp = tempfile.mkdtemp()


def wait(url):
    for _ in range(100):
        try:
            if http.get(url).status_code < 500: return
        except httpx.HTTPError: pass
        time.sleep(.1)
    raise RuntimeError(f"{url} did not start")


rego = """package app
import rego.v1
default allow := false
allow if { some g in data.grants; some x in array.concat(input.groups, ["everyone"]); x in g.groups
  g.action == input.action; g.type == input.resource.type; some i in g.ids; i in [input.resource.id, "*"] }
"""
open(f"{tmp}/p.rego", "w").write(rego)
json.dump({"grants": GRANTS}, open(f"{tmp}/data.json", "w"))
procs = [subprocess.Popen([f"{C}/opa/root/opa", "run", "-s", "-a", "127.0.0.1:18181", f"{tmp}/p.rego", f"{tmp}/data.json"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([f"{C}/openfga/root/openfga", "run", "--http-addr", "127.0.0.1:18080", "--grpc-addr", "127.0.0.1:18082", "--playground-enabled=false", "--metrics-enabled=false",
                           "--experimentals", "authzen", "--authzen-base-url", "http://127.0.0.1:18080"], stdout=subprocess.DEVNULL, stderr=open(f"{tmp}/fga.log", "w"))]
try:
    wait("http://127.0.0.1:18181/health"); wait("http://127.0.0.1:18080/healthz")
    base = "http://127.0.0.1:18080"
    store = http.post(f"{base}/stores", json={"name": "proof"}).json()["id"]
    who = {"directly_related_user_types": [{"type": "group", "relation": "member"}, {"type": "user", "wildcard": {}}]}
    types = [{"type": "user"}, {"type": "group", "relations": {"member": {"this": {}}}, "metadata": {"relations": {"member": {"directly_related_user_types": [{"type": "user"}]}}}}]
    types += [{"type": t, "relations": {a: {"this": {}} for a in ("use", "read")}, "metadata": {"relations": {a: who for a in ("use", "read")}}} for t in ("source", "document", "api", "image")]
    r = http.post(f"{base}/stores/{store}/authorization-models", json={"schema_version": "1.1", "type_definitions": types}); r.raise_for_status()
    ids = {"source": ["database", "documents", "api", "images"]}
    tuples = [{"user": f"user:{p.id}", "relation": "member", "object": f"group:{g}"} for p in PEOPLE.values() for g in p.claims["groups"]]
    for g in GRANTS:
        for grp, i in itertools.product(g["groups"], g["ids"]):
            for real in (ids[g["type"]] if i == "*" else [i]):
                tuples.append({"user": "user:*" if grp == "everyone" else f"group:{grp}#member", "relation": g["action"], "object": f"{g['type']}:{real}"})
    r = http.post(f"{base}/stores/{store}/write", json={"writes": {"tuple_keys": tuples}}); r.raise_for_status()

    systems = {"file": RuleFile(GRANTS), "opa": OPA("http://127.0.0.1:18181/v1/data/app/allow"), "openfga": AuthZEN(f"{base}/stores/{store}")}
    callers = list(PEOPLE.values()) + [Caller("stranger", {"groups": []})]
    things = [("source", i) for i in ids["source"]] + sorted({(g["type"], i) for g in GRANTS for i in g["ids"] if i != "*"}) + [("document", "nosuch"), ("image", "nosuch")]
    rows, diff = 0, []
    count = {True: 0, False: 0}
    for c, (t, i), a in itertools.product(callers, things, ("use", "read")):
        got = {n: s.allowed(c, a, {"type": t, "id": i}) for n, s in systems.items()}
        rows += 1; count[got["file"]] += 1
        if len(set(got.values())) > 1: diff.append([c.id, a, t, i, got])
finally:
    for p in procs: p.kill()
time.sleep(.3)
down = [s.allowed(PEOPLE["ana"], "use", {"type": "source", "id": "database"}) for n, s in systems.items() if n != "file"]
ok = not diff and rows > 100 and count[True] > 20 and down == [False, False]
report("6a", ok, f"{rows} decisions ({count[True]} yes, {count[False]} no), {len(diff)} disagreements between file, OPA and OpenFGA; servers switched off means no: {down == [False, False]}", disagreements=diff[:20])
