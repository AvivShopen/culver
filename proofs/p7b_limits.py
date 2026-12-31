"""Claim 7b: a run stays within its limits, also when prices are random, calls fail or never end, forms are hostile and
the process is killed again and again. No finished step is repeated.

A meter outside the core adds up what was really spent. A run passes if the meter never shows more than the limit, and
never more than the core reports.

"Repeated" means that the model is asked for a finished step again, that one is paid for again, or that one is stored
twice. Reading is counted apart: when a run is resumed, the core reads once more what a source had shown to this person
by its own judgement, because only the source can tell whether they may still see it (see still_holds in the core).
Steps that the core took by itself before it asked the model are not among the finished steps counted here, because the
model never asked for them. They may not be stored twice either.

A model that cannot say what its next call costs at most cannot be held to a cost limit exactly. Such models get runs of
their own, and the result says how often and how far they went over.
"""
import logging
import random
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter

from culver.core import Caller, Core, Item, Limits, Request, SourceError
from culver.models import Scripted
from culver.permissions import Everyone, RuleFile
from culver.runs import Store
from proofs.company import ADMIN, PEOPLE, STOCK, Service, permissions, sources, start_service
from proofs.report import report

SKUS = list(STOCK)
PRICE = .01  # of every model call in the runs that are killed


class Counting:
    """Looks up three articles a turn, then answers. What comes next depends only on what is already done.
    Writes down what it costs before it replies, so the meter also knows about a call that was killed."""

    def __init__(self, meter): self.meter = meter
    def most(self, *a): return PRICE

    def next(self, system, transcript, schema, most=None):
        with open(self.meter, "a") as f: f.write(f"{transcript.count('YOU fetched')}\n")
        time.sleep(.08)
        missing = [s for s in SKUS if f"YOU fetched api: /stock/{s}\n" not in transcript]
        if missing:
            return {"action": "fetch", "fetches": [{"source": "api", "input": f"/stock/{s}"} for s in missing[:3]]}, PRICE
        return {"action": "answer", "output": "done", "evidence": [f"e{i + 1}" for i in range(len(SKUS))]}, PRICE


def core(url, meter):
    return Core(Counting(meter), sources(None, url), permissions(), store=Store(ADMIN))


REQ = Request(PEOPLE["ana"], "stock of everything", limits=Limits(steps=50, cost_usd=PRICE * (len(SKUS) + 4)))
if len(sys.argv) > 3:  # the child process that gets killed
    c = core(sys.argv[1], sys.argv[3]); print("ready", flush=True); c.handle(REQ, sys.argv[2]); sys.exit()

logging.disable(logging.CRITICAL)  # thousands of failures on purpose
ANA, url = PEOPLE["ana"], start_service()
src = sources(None, url)


# --- 1. a model that never stops ---

class Endless:
    def __init__(self, cost=0, wait=0): self.cost, self.wait = cost, wait
    def next(self, *a):
        time.sleep(self.wait)
        return {"action": "fetch", "source": "api", "input": "/stock/PMP-1"}, self.cost


def timed(core, req):
    t = time.monotonic(); r = core.handle(req); return r, time.monotonic() - t


lim = {}
r = Core(Endless(), src, permissions()).handle(Request(ANA, "q", limits=Limits(steps=9))); lim["steps"] = (r.status, len(r.steps) <= 9, len(r.steps))
r = Core(Endless(cost=.03), src, permissions()).handle(Request(ANA, "q", limits=Limits(steps=99, cost_usd=.10))); lim["cost"] = (r.status, r.cost_usd <= .10 + 1e-9, round(r.cost_usd, 3))
for name, wait in (("time", .2), ("hanging model", 6)):
    r, took = timed(Core(Endless(wait=wait), src, permissions()), Request(ANA, "q", limits=Limits(steps=99, seconds=1))); lim[name] = (r.status, took <= 1.1, round(took, 2))


# --- 2. slow parts around the model, and forms that are made to take forever ---

class Facts:
    name = "facts"
    def __init__(self, wait=0): self.wait = wait
    def describe(self, caller, allow): time.sleep(self.wait); return "facts"
    def fetch(self, caller, text, allow): return [Item("facts: 1", "one")]


class SlowPermissions(Everyone):
    def allowed(self, *a): time.sleep(.3); return True


def named(n):
    f = Facts(); f.name = f"facts{n}"; return f


def nested(levels):
    """Every level asks for the next one twice, so the work doubles with each."""
    return {"$ref": "#/$defs/a0", "$defs": {f"a{levels}": {"type": "string"},
            **{f"a{i}": {"allOf": [{"$ref": f"#/$defs/a{i + 1}"}] * 2} for i in range(levels)}}}


def answer(output): return [{"action": "fetch", "source": "facts", "input": "1"}, {"action": "answer", "output": output, "evidence": ["e1"]}]


slow = {
    "slow permissions": (Scripted([{"action": "refuse"}]), [named(i) for i in range(9)], SlowPermissions(), None),
    "slow description": (Scripted([{"action": "refuse"}]), [Facts(wait=4)], Everyone(), None),
    **{f"pattern, {n} letters": (Scripted(answer("a" * n + "!")), [Facts()], Everyone(), {"type": "string", "pattern": p})
       for n, p in ((26, "^(a+)+$"), (32, "^(a|aa)+$"), (60, "^(a+)+$"), (5000, "^(a*)*$"))},
    **{f"form nested {n} deep": (Scripted(answer("x")), [Facts()], Everyone(), nested(n)) for n in (12, 16, 20, 40)},
    "form in a circle": (Scripted(answer("x")), [Facts()], Everyone(), {"$ref": "#"}),
}
ticks, stop = [], threading.Event()


def tick():
    while not stop.wait(.005): ticks.append(time.monotonic())


watcher = threading.Thread(target=tick); watcher.start()
times = {}
for name, (model, s, p, form) in slow.items():
    try:
        r, took = timed(Core(model, s, p), Request(Caller("a"), "q", form, Limits(seconds=1)))
        times[name] = (r.status, took <= 1.1, round(took, 2))
    except Exception as e:
        times[name] = (type(e).__name__, False, None)
stop.set(); watcher.join()
freeze = max(b - a for a, b in zip(ticks, ticks[1:], strict=False))


# --- 3. random prices, failures, crashes and lost access ---

PAPERS = [f"paper{i}" for i in range(6)]


class Meter:
    def __init__(self): self.spent, self.leaks, self.lock = 0.0, [], threading.Lock()


class Papers:
    """Costs nothing. The permission system decides who may read what, and which titles are listed."""
    name = "papers"
    def describe(self, caller, allow): return "papers: " + ", ".join(f"SECRET-{p}." for p in PAPERS if allow("read", {"type": "document", "id": p}))
    def fetch(self, caller, text, allow):
        return [Item(f"papers: {text}", f"SECRET-{text}")] if allow("read", {"type": "document", "id": text}) else []


class Paid(Papers):
    """Pays a random price for each fetch, sometimes without a result."""
    name = "pictures"
    def __init__(self, rnd, meter, high): self.rnd, self.meter, self.high = rnd, meter, high
    def most(self, caller, text): return self.high
    def fetch(self, caller, text, allow):
        with self.meter.lock:  # several looks can be under way at once
            cost, luck, wait = self.rnd.uniform(0, self.high), self.rnd.random(), self.rnd.choice([0, 0, .002])
            self.meter.spent += cost
        time.sleep(wait)
        if luck < .1: raise SourceError("the picture cannot be read", cost)
        if luck < .2: raise RuntimeError("bad reply after paying")
        return [Item(f"pictures: {text}", "a picture", cost=cost)]


class Priced:
    """Every call has a random price: some rise with each call, and some are far dearer than all before."""

    def __init__(self, rnd, meter, prices, revoked, die):
        self.rnd, self.meter, self.prices, self.revoked, self.die = rnd, meter, prices, revoked, die

    def next(self, system, transcript, schema, most=None):
        self.meter.leaks += [p for p in self.revoked if f"SECRET-{p}" in system + transcript]
        price = next(self.prices) if most is None else min(self.price, most)  # the service cuts a reply off when the money is used up
        self.meter.spent += price
        self.die -= 1
        if self.die == 0: raise RuntimeError("the process dies here, and nobody hears what this call cost")
        kind = self.rnd.random()
        if kind < .1: return {"action": "answer", "output": system[-200:], "evidence": []}, price  # a bad answer that repeats the titles
        if kind < .2: return {"action": "answer", "output": "x", "evidence": ["e1"]}, price
        wanted = [{"source": "pictures" if self.rnd.random() < .5 else "papers", "input": self.rnd.choice(PAPERS)}
                  for _ in range(self.rnd.choice([1, 1, 2, 3, 6]))]
        titles = re.findall(r"SECRET-\w+", system)
        if titles and self.rnd.random() < .2: wanted[0]["input"] = f"anything about {self.rnd.choice(titles)}"  # a search that repeats a title
        return {"action": "fetch", "fetches": wanted}, price


class Knowing(Priced):
    def most(self, *a):
        self.price = next(self.prices)
        return self.price * self.rnd.choice([1, 1, 1.5, 4])


def prices(rnd, limit):
    kind, base = rnd.choice(["any", "rising", "one dear"]), limit * rnd.uniform(.01, .3)
    n = 0
    while True:
        n += 1
        yield {"any": rnd.expovariate(1 / base), "rising": base * 1.4**n, "one dear": base * (.1 if rnd.random() < .8 else 20)}[kind]


def simulate(seed, kind, store):
    rnd, meter = random.Random(seed), Meter()
    limit, readable = rnd.choice([.02, .1, .25, 1.0]), list(PAPERS)
    req = Request(Caller("ana", {"groups": ["all"]}), "q", limits=Limits(steps=25, cost_usd=limit))
    costs, run_id, revoked, highest = prices(rnd, limit), None, [], 0.0
    for attempt in range(1, 9):
        grants = RuleFile([{"groups": ["all"], "action": "use", "type": "source", "ids": ["*"]},
                           {"groups": ["all"], "action": "read", "type": "document", "ids": readable}])
        model = kind(rnd, meter, costs, revoked, rnd.randint(1, 8))
        r = Core(model, [Papers(), Paid(rnd, meter, limit * .15)], grants, store=store).handle(req, run_id)
        run_id, highest = r.run_id, max(highest, r.cost_usd)
        if r.status != "model_error": break
        if rnd.random() < .5 and len(readable) > 1:  # somebody loses access while the run lies still
            revoked = [*revoked, readable.pop(rnd.randrange(len(readable)))]
    return {"seed": seed, "limit": limit, "attempts": attempt, "status": r.status, "spent": round(meter.spent, 6), "reported": round(r.cost_usd, 6),
            "over": meter.spent > limit + 1e-9, "hidden": meter.spent > r.cost_usd + 1e-6, "steps": len(r.steps), "leaks": meter.leaks}


store = Store(ADMIN)
knowing = [simulate(seed, Knowing, store) for seed in range(400)]
unknowing = [simulate(seed, Priced, store) for seed in range(1000, 1200)]
over = [x for x in knowing if x["over"] or x["hidden"]]
over_unknowing = [x for x in unknowing if x["over"]]
leaks = [x for x in knowing + unknowing if x["leaks"]]


# --- 4. a call that goes on after the time was up is paid for all the same ---

class Late:
    def __init__(self, meter): self.meter = meter
    def most(self, *a): return .04
    def next(self, *a): time.sleep(.3); self.meter.spent += .04; return {"action": "refuse"}, .04


late = []
for _ in range(10):
    m = Meter(); r = Core(Late(m), [Papers()], Everyone()).handle(Request(Caller("a"), "q", limits=Limits(seconds=.1, cost_usd=.05)))
    time.sleep(.3); late.append((r.status, m.spent <= r.cost_usd + 1e-9, r.cost_usd, m.spent))


# --- 5. a process that is really killed, up to three times for each run ---

rnd, trials = random.Random(3), []
while len(trials) < 15:
    meter = tempfile.NamedTemporaryFile(suffix=".txt")
    run_id = store.open(None, REQ).run_id
    Service.calls.clear()
    saved = []
    for _ in range(rnd.randint(1, 3)):
        p = subprocess.Popen([sys.executable, "-m", "proofs.p7b_limits", url, run_id, meter.name], stdout=subprocess.PIPE)
        p.stdout.readline()
        time.sleep(rnd.uniform(.05, .25)); p.send_signal(signal.SIGKILL); p.wait(); p.stdout.close()
        saved.append(store.db.execute("select count(*) from culver.steps where run_id = %s and step->'ahead' is null", [run_id]).fetchone()[0])
    if saved[-1] == len(SKUS) and store.db.execute("select status from culver.runs where id = %s", [run_id]).fetchone()[0] != "running":
        continue  # it finished before it could be killed
    asked, read = len(open(meter.name).readlines()), Counter(Service.calls)
    res = core(url, meter.name).handle(REQ, run_id)
    calls = [int(x) for x in open(meter.name).readlines()]
    checks = sum((Counter(Service.calls) - read).values()) - (len(SKUS) - saved[-1])
    rows = [s for s, in store.db.execute("select step->>'input' from culver.steps where run_id = %s", [run_id])]
    trials.append({"finished_steps_when_killed": saved, "finished": res.status == "answered" and len(res.evidence) == len(SKUS),
                   "asked_again": [c for c in calls[asked:] if c < saved[-1]], "stored_twice": len(rows) - len(set(rows)), "read_again_as_a_check": checks,
                   "spent": round(len(calls) * PRICE, 4), "reported": res.cost_usd, "limit": REQ.limits.cost_usd,
                   "within": len(calls) * PRICE <= res.cost_usd + 1e-9 and res.cost_usd <= REQ.limits.cost_usd + 1e-9})


# --- 6. who can go on with a run ---

try: core(url, meter.name).handle(Request(PEOPLE["ben"], REQ.question), run_id); stolen = True
except PermissionError: stolen = False
twice = []
for _ in range(10):
    run_id, out, start = store.open(None, REQ).run_id, [], threading.Barrier(4)

    def resume(run_id=run_id, out=out, start=start):
        c = core(url, meter.name); start.wait()
        try: out.append(c.handle(REQ, run_id).status)
        except ValueError: out.append("refused")

    ts = [threading.Thread(target=resume) for _ in range(4)]; [t.start() for t in ts]; [t.join() for t in ts]
    twice.append(sorted(out))

repeated = sum(len(t["asked_again"]) + t["stored_twice"] for t in trials)
mid = sum(0 < t["finished_steps_when_killed"][-1] < len(SKUS) for t in trials)
one_each = sum(x == ["answered"] + ["refused"] * 3 for x in twice)
ok = (all(s == "limit" and good for s, good, _ in lim.values()) and all(good for _, good, _ in times.values()) and freeze < .3
      and not over and not leaks and all(s == "limit" and good for s, good, *_ in late)
      and all(t["finished"] and t["within"] for t in trials) and not repeated and mid >= 8 and not stolen and one_each == len(twice))
line = lambda x: ", ".join(f"{k} {v}" for k, v in x.items() if v not in (False, []))
worst = max((x["spent"] / x["limit"] for x in over_unknowing), default=1)
report("7b", ok,
       f"limits {lim}; {sum(g for _, g, _ in times.values())} of {len(times)} slow parts and hostile forms ended in time, longest freeze of another thread {freeze:.2f} s; "
       f"{len(knowing)} runs with random prices and {sum(x['attempts'] - 1 for x in knowing)} crashes: {len(over)} over the cost limit or spent more than reported; "
       f"{len(leaks)} of {len(knowing) + len(unknowing)} runs showed the model something the person had lost access to; "
       f"{len(trials)} runs killed for real ({mid} in the middle), {sum(t['finished'] for t in trials)} finished after resuming, {repeated} finished steps repeated "
       f"({sum(t['read_again_as_a_check'] for t in trials)} read once more to check access); {one_each} of {len(twice)} runs resumed 4 times at once gave one answer; "
       f"another person can resume the run: {stolen}. "
       f"NOT covered by the claim: a model that cannot say what a call costs at most went over in {len(over_unknowing)} of {len(unknowing)} runs, at worst to {worst:.1f} times the limit",
       limits=lim, slow_parts_and_hostile_forms=times, longest_freeze=round(freeze, 3), over=over, leaks=leaks, late=late, trials=trials, resumed_at_once=twice,
       random_prices=[line(x) for x in knowing], models_that_cannot_say=[line(x) for x in unknowing])
