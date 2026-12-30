"""Claim 7b: limits hold against a model that never stops, and a killed run resumes without repeating work."""
import random
import signal
import subprocess
import sys
import time

from backbone.core import Core, Limits, Request
from backbone.models import Scripted
from backbone.runs import Store
from proofs.company import ADMIN, PEOPLE, STOCK, Service, permissions, sources, start_service
from proofs.report import report

SKUS = list(STOCK)


def script(calls, system, transcript):
    """Look up every article in turn, then answer. What comes next depends only on what is already done."""
    done = transcript.count("YOU fetched")
    time.sleep(.03)
    if done < len(SKUS):
        return {"action": "fetch", "source": "api", "input": f"/stock/{SKUS[done]}"}
    return {"action": "answer", "output": "done", "evidence": [f"e{i + 1}" for i in range(done)]}


def core(url):
    return Core(Scripted(script), sources(None, url), permissions(), store=Store(ADMIN))


REQ = Request(PEOPLE["ana"], "stock of everything")
if len(sys.argv) > 2:  # the child process that gets killed
    c = core(sys.argv[1]); print("ready", flush=True); c.handle(REQ, sys.argv[2]); sys.exit()


class Endless:
    def __init__(self, cost=0, wait=0): self.cost, self.wait, self.calls = cost, wait, 0
    def next(self, *a):
        self.calls += 1; time.sleep(self.wait)
        return {"action": "fetch", "source": "api", "input": "/stock/PMP-1"}, self.cost


url = start_service()
src = sources(None, url)
lim = {}
m = Endless(); r = Core(m, src, permissions()).handle(Request(PEOPLE["ana"], "q", limits=Limits(steps=9))); lim["steps"] = (r.status, len(r.steps) <= 9, len(r.steps))
m = Endless(cost=.03); r = Core(m, src, permissions()).handle(Request(PEOPLE["ana"], "q", limits=Limits(steps=99, cost_usd=.10))); lim["cost"] = (r.status, r.cost_usd <= .10 + 1e-9, round(r.cost_usd, 3))
m = Endless(wait=.2); t = time.time(); r = Core(m, src, permissions()).handle(Request(PEOPLE["ana"], "q", limits=Limits(steps=99, seconds=1))); lim["time"] = (r.status, time.time() - t <= 1.1, round(time.time() - t, 2))
m = Endless(wait=6); t = time.time(); r = Core(m, src, permissions()).handle(Request(PEOPLE["ana"], "q", limits=Limits(seconds=1))); lim["hanging model"] = (r.status, time.time() - t <= 1.1, round(time.time() - t, 2))

rnd, store, trials = random.Random(3), Store(ADMIN), []
for k in range(15):
    run_id, _ = store.open(None, REQ)
    Service.calls.clear()
    p = subprocess.Popen([sys.executable, "-m", "proofs.p7b_limits", url, run_id], stdout=subprocess.PIPE)
    p.stdout.readline()
    time.sleep(rnd.uniform(.05, .45)); p.send_signal(signal.SIGKILL); p.wait()
    saved = store.db.execute("select count(*) from backbone.steps where run_id = %s", [run_id]).fetchone()[0]
    before = list(Service.calls)
    res = core(url).handle(REQ, run_id)
    again = [c for c in Service.calls[len(before):] if c in before[:saved]]
    trials.append({"killed_after": saved, "finished": res.status == "answered" and len(res.evidence) == len(SKUS), "repeated": again})
try:
    core(url).handle(Request(PEOPLE["ben"], REQ.question), run_id); stolen = True
except PermissionError:
    stolen = False
mid = sum(0 < t["killed_after"] < len(SKUS) for t in trials)
ok = all(s == "limit" and good for s, good, _ in lim.values()) and all(t["finished"] and not t["repeated"] for t in trials) and mid >= 8 and not stolen
report("7b", ok, f"limits {lim}; {len(trials)} runs killed ({mid} in the middle), {sum(t['finished'] for t in trials)} finished after resuming, {sum(len(t['repeated']) for t in trials)} finished steps repeated; another person can resume the run: {stolen}", limits=lim, trials=trials)
