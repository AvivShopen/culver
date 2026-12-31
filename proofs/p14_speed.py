"""Claim 14: it is fast, and steadily so.

To prove it, send the questions straight to the AI service, from your own computer. You need Python 3.12 or later with
pip 25.1 or later, Docker and a key for the Anthropic API. In the folder of this project (give the database a few
seconds to start):

    pip install --group dev -e .
    docker run --rm -d --name culver-db -p 127.0.0.1:5544:5432 -e POSTGRES_USER=admin -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
    python -m proofs.company
    export ANTHROPIC_API_KEY=...
    python -m proofs.p14_speed --through service --stop-at-usd 2

The last command tells what it will cost and saves every request in proofs/results/. If it stops, give it again and it
goes on where it was. For a first look without a key there is `--through command`, which uses the `claude` command. The
claim says "sent straight to the AI service", so such a run never counts as passed, whatever it measures.

What is sent: the 60 company questions of claim 15, one at a time in 5 rounds; the same 300 requests with 20 at once;
then 1,000 runs of saved answers. Both claims read the requests sent one at a time from the same file. Every file
holds one run: one set of questions, one connection, one model, one version of the code.

There are three sets of questions, chosen with `--questions`, and all three are used up: each has been run, and the
product was made faster with them in view. So a run with them never counts as passed either. A proof needs a new set.
Until there is one, proofs/practice.py gives a quick look with all of them.

How it is measured, decided before the first run:
- p95 is the shortest time within which at least 95 of 100 requests were done: with n requests, sorted by time, it is
  number 95 * n / 100, rounded up. For 60 requests that is the 57th.
- Its range comes from drawing the questions anew 2,000 times. With 200 requests only 10 lie above the p95, so the
  p95 itself is uncertain, and this shows how much.
- For the marks, a request that failed, crashed or ran out of time counts as slower than any limit, so failing fast never
  looks like being fast. The other figures show the time it really took, and how many failed.
- A round's p95 and "p95 grows" are taken over all questions, whether they need one source or several.
- Our own share is the time of a request during which no call to the AI was under way. It is judged on the requests
  sent one at a time, like the first marks, and also reported for 20 at once.
- The questions of the public set, if the file has any, are reported but not judged: they have 3 or 6 rounds, not 5.
"""
import argparse
import copy
import hashlib
import inspect
import json
import math
import os
import platform
import random
import statistics
import subprocess
import threading
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from culver.core import Core, Request, Result
from culver.models import Claude, Scripted
from culver.runs import Saved
from culver.settings import CLAUDE
from proofs import gate_questions, gate_questions_2, gate_questions_3
from proofs.company import ADMIN, PEOPLE, RULES, permissions, sources, start_service
from proofs.gate_questions import check, is_right
from proofs.live import CHEAP, admin
from proofs.p8_saved import CASES, NoModel, reference
from proofs.questions import STR, form
from proofs.report import OUT, report

QUESTION_SETS = {1: gate_questions, 2: gate_questions_2, 3: gate_questions_3}
USED_UP = {1, 2, 3}  # seen while the product was built, so nothing is proven with them any more
ROUNDS, AT_ONCE, SAVED_RUNS = 5, 20, 1000
PRICES = {CHEAP: (0.10, 0.50)}  # dollars per million tokens, in and out
USUAL_COST = 0.0013  # dollars per request, from claims 2, 9 and 10
CONNECTIONS = {"service": "straight to the AI service", "command": "through the claude command"}
ROOT = Path(__file__).resolve().parent.parent


# --- the connection to the AI -----------------------------------------------------------------------------------

class Listener:
    """Takes the place of the subprocess module inside the adapter for the `claude` command. The command says how long
    it took and how long the AI service took, but the adapter drops that."""
    heard = threading.local()  # requests run side by side, each call to the AI in a thread of its own

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def run(self, *args, **kw):
        self.heard.times = {}
        done = subprocess.run(*args, **kw)
        with suppress(ValueError, IndexError):
            said = json.loads([line for line in done.stdout.splitlines() if line.startswith("{")][-1])
            self.heard.times = {k: said.get(k) for k in ("duration_ms", "duration_api_ms", "num_turns")}
        return done


def connect(through, name, effort=None):
    options = {"effort": effort} if effort else {}
    if through == "service":
        if name not in PRICES:
            raise SystemExit(f"add the price of {name} to PRICES first: the cost limit needs it")
        adapter, options["price"] = Claude, PRICES[name]
    else:
        from proofs import claude_cli  # only here: a run straight to the service does not need it

        adapter, claude_cli.subprocess = claude_cli.ClaudeCLI, Listener()
    if effort and "effort" not in inspect.signature(adapter).parameters:
        raise SystemExit(f"{adapter.__name__} has no setting for effort yet")
    return adapter(name, **options)


class Stopwatch:
    """Passes everything on to the model and notes when each call to it began and ended."""

    def __init__(self, model):
        self.model, self.calls = model, []

    def __getattr__(self, name):
        return getattr(self.model, name)

    def next(self, *args, **kw):
        return self._timed("next", *args, **kw)

    def look(self, *args, **kw):
        return self._timed("look", *args, **kw)

    def _timed(self, kind, *args, **kw):
        call = {"kind": kind, "began": time.monotonic(), "ended": None, "error": None, "command": None}
        self.calls.append(call)  # the list of this request, even if the call goes on after the core gave up on it
        try:
            return getattr(self.model, kind)(*args, **kw)
        except Exception as e:
            call["error"] = type(e).__name__
            raise
        finally:
            call["ended"] = time.monotonic()
            call["command"] = getattr(Listener.heard, "times", None) or None


def waited(calls, began, ended):
    """The time during which at least one call to the AI was under way, within this request."""
    total, reached = 0.0, began
    for start, stop in sorted((c["began"], min(c["ended"] or ended, ended)) for c in calls):
        total += max(0.0, stop - max(start, reached))
        reached = max(reached, stop)
    return total


# --- one run and its file ---------------------------------------------------------------------------------------

def code_version():
    """Changes when anything changes that could change an answer or its time."""
    files = [*ROOT.glob("culver/**/*.py"), *ROOT.glob("proofs/gate_questions*.py"), *(ROOT / "proofs" / f for f in ("claude_cli.py", "company.py", "p9_public_questions.py"))]
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


class Run:
    """One line per request, written as soon as it is done. The first line says what was tested, and the run only goes
    on with exactly that, so two sets of questions, connections, models or versions can never end up in one file."""

    def __init__(self, path, **about):
        self.path, self.results = Path(path), []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(self.path, "a+b")
        self.file.seek(0)
        text = self.file.read()
        complete = text[:text.rfind(b"\n") + 1]
        self.file.truncate(len(complete))  # half a line is left when the script is killed while it writes
        lines = [json.loads(line) for line in complete.split(b"\n") if line]
        if not lines:
            self.about = {**about, "started": now()}
            self._write(self.about)
            return
        self.about, self.results = lines[0], lines[1:]
        if other := {k: self.about.get(k) for k in about if self.about.get(k) != about[k]}:
            raise SystemExit(f"{self.path} holds a run with {other}, and this one has {({k: about[k] for k in other})}. Name another file with --run.")
        if twice := [k for k, n in Counter(map(key, self.results)).items() if n > 1]:
            raise SystemExit(f"{self.path} holds these requests twice: {twice[:5]}")

    def _write(self, record):
        self.file.write(json.dumps(record, default=str).encode() + b"\n")
        self.file.flush()
        os.fsync(self.file.fileno())

    def add(self, record):
        self._write(record)
        self.results.append(record)

    def part(self, name):
        return [r for r in self.results if r["part"] == name]

    def cost(self):
        """What the core knows of. The price of a call it stopped waiting for is never reported to it."""
        return sum(r["cost"] for r in self.results)

    def __str__(self):
        a = self.about
        return f"question set {a['questions']}, {a['connection']}, {a['model']}, effort {a['effort']}, {a['at_once']} at a time, code {a['code']}, started {a['started']}, file {self.path.name}"


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def key(record):
    return record["part"], record["round"], record["id"]


def arguments(about):
    p = argparse.ArgumentParser(description=about.split("\n")[0])
    p.add_argument("--through", choices=CONNECTIONS, required=True, help="the AI service itself (needs ANTHROPIC_API_KEY) or the claude command")
    p.add_argument("--stop-at-usd", type=float, required=True, help="no request is sent that could bring the cost of the whole run above this")
    p.add_argument("--questions", type=int, choices=QUESTION_SETS, default=max(QUESTION_SETS), help=f"which set of questions (used up: {sorted(USED_UP)}, default: %(default)s)")
    p.add_argument("--model", default=CHEAP)
    p.add_argument("--effort", default=CLAUDE["effort"], help="how much the model may think (default: %(default)s, as in a new setup)")
    p.add_argument("--run", help="file for the raw results, to keep an earlier run or go on with one")
    return p


def open_run(args, at_once=1):
    name = f"claims_14_15_questions_{args.questions}_{args.through}" + (f"_{at_once}_at_once" if at_once > 1 else "") + ".jsonl"
    computer = f"{platform.system()} {platform.machine()}, {os.cpu_count()} processors, Python {platform.python_version()}"
    return Run(args.run or os.path.join(OUT, name), questions=args.questions, connection=CONNECTIONS[args.through], model=args.model, effort=args.effort or "as the model has it",
               at_once=at_once, code=code_version(), computer=computer)


def only_one():
    """Two runs at the same time would slow each other down and could pay for the same requests twice.
    The lock lasts as long as the connection that is returned."""
    db = admin()
    db.autocommit = True
    if not db.execute("select pg_try_advisory_lock(1415)").fetchone()[0]:
        raise SystemExit("claim 14 or 15 is already running on this database")
    return db


# --- sending requests -------------------------------------------------------------------------------------------

@dataclass
class Ask:
    part: str  # company, public or load
    round: int
    id: str
    core: str  # which core gets it
    request: Request
    judge: Callable  # takes the result and returns what to keep with it, at least whether it is "right"


def company_verdict(fact, question, result):
    return {"question": question, "fact": fact.id, "sources": fact.sources, "want": fact.answer, "right": is_right(fact, result)}


def company_asks(part, facts):
    """Every question once per round, each round in an order of its own that is the same in every run."""
    asks = []
    for n in range(1, ROUNDS + 1):
        one_round = [Ask(part, n, f"{fact.id} / {i}", "company", Request(PEOPLE[fact.who], words, fact.form), partial(company_verdict, fact, words))
                     for fact in facts for i, words in enumerate(fact.wordings, 1)]
        random.Random(f"{part} {n}").shuffle(one_round)
        asks += one_round
    return asks


def company_core(shared, watch):
    """All workers share the sources, as in a server. Only the pictures are read through the worker's own stopwatch."""
    own = [copy.copy(s) for s in shared]
    for s in own:
        if hasattr(s, "eyes"):
            s.eyes = watch
    return Core(watch, own, permissions(), RULES)


def read_ahead(run, shared, model, stop_at):
    """What a server does when it starts, before anybody asks: read each picture once. It is paid again whenever a run goes
    on, so the run keeps what it cost each time."""
    for source in shared:
        if hasattr(source, "read_ahead"):
            each = model.most_to_look("") if hasattr(model, "most_to_look") else USUAL_COST
            if run.cost() + each * len(source.images) > stop_at:
                raise SystemExit(f"reading the pictures could pass the limit of ${stop_at}")
            source.eyes, began = model, time.monotonic()
            number, spent = source.read_ahead()
            run.add({"part": "pictures", "round": len(run.part("pictures")) + 1, "id": "read ahead", "cost": spent})
            print(f"read {number} pictures beforehand in {time.monotonic() - began:.1f} s for ${spent:.4f}, as a server does when it starts")


def put(ask, cores, watch, at_once, under_way):
    """Send one request and return everything worth keeping about it."""
    watch.calls = calls = []
    when, began = now(), time.monotonic()
    try:
        result = cores[ask.core].handle(ask.request)
    except Exception as e:  # a crash is a failure that took this long
        result = Result("crashed", reason=f"{type(e).__name__}: {e}"[:300])
    ended = time.monotonic()
    calls = [dict(c) for c in calls]
    return {"part": ask.part, "round": ask.round, "id": ask.id, "when": when, "at_once": at_once, "under_way": under_way,
            "seconds": round(ended - began, 6), "own_seconds": round(ended - began - waited(calls, began, ended), 6),
            "status": result.status, "output": result.output, "reason": result.reason, "cost": result.cost_usd,
            "evidence": [e.get("ref") for e in result.evidence],
            "steps": [[s.get("source"), str(s.get("input") or s.get("problem"))[:300]] for s in result.steps],
            "calls": [{"kind": c["kind"], "after": round(c["began"] - began, 4), "seconds": round(min(c["ended"] or ended, ended) - c["began"], 6), "error": c["error"],
                       "command": c["command"]} for c in calls],
            **ask.judge(result)}


def send(run, asks, model, make_cores, at_once, stop_at):
    """Send the requests that the run does not have yet, and save each one before its worker sends the next."""
    have = {key(r) for r in run.results}
    todo = deque(a for a in asks if (a.part, a.round, a.id) not in have)
    lock, stop = threading.Lock(), threading.Event()
    under_way, failed_in_a_row, why = 0, 0, ""

    def work():
        nonlocal under_way, failed_in_a_row, why
        watch = Stopwatch(model)
        cores = make_cores(watch)
        while not stop.is_set():
            with lock:
                if not todo:
                    return
                dearest = max([r["cost"] for r in run.results if r["part"] != "pictures"], default=USUAL_COST) or USUAL_COST
                if run.cost() + dearest * (under_way + 1) > stop_at:
                    why = f"the next request could pass the limit of ${stop_at}"
                    stop.set()
                    return
                ask, under_way = todo.popleft(), under_way + 1
                busy = under_way
            record = put(ask, cores, watch, at_once, busy)
            with lock:
                under_way -= 1
                run.add(record)
                failed_in_a_row = failed_in_a_row + 1 if record["status"] in ("model_error", "crashed") else 0
                if failed_in_a_row >= 3 + 2 * at_once:  # an outage or a used-up allowance, not a property of the product
                    why = f"{failed_in_a_row} requests in a row failed, the last one with: {record['reason']} (they stay in the file and count)"
                    stop.set()

    with ThreadPoolExecutor(at_once) as pool:
        try:
            for job in as_completed([pool.submit(work) for _ in range(at_once)]):
                job.result()
        finally:
            stop.set()  # after Ctrl-C, requests under way are still finished and saved
    if why:
        raise SystemExit(f"stopped after ${run.cost():.4f}: {why}. What was measured is saved in {run.path}; give the same command again to go on.")


def prepare(run, asks, args):
    """Say what this will cost, then make sure that the AI answers at all. Returns the model, or None if nothing is left."""
    print(f"run: {run}")
    left = len(asks) - sum(r["part"] in {a.part for a in asks} for r in run.results)
    if not left:
        return None
    paid = [r["cost"] for r in run.results if r["cost"] and r["part"] != "pictures"]
    each = statistics.mean(paid) if paid else USUAL_COST
    print(f"{left} of {len(asks)} requests to go, about ${left * each:.2f} at ${each:.4f} each; spent so far ${run.cost():.2f}, limit ${args.stop_at_usd:.2f}", flush=True)
    model = connect(args.through, args.model, args.effort)
    try:  # a wrong key should stop here and not fill the run with failures; this costs a small part of a cent
        model.next("You check a connection.", "Reply with the word ready.", form(word=STR))
    except Exception as e:
        raise SystemExit(f"the AI does not answer: {type(e).__name__}: {e}") from None
    return model


# --- saved answers ----------------------------------------------------------------------------------------------

def repeat_saved(run, shared):
    """Run the five saved answers of claim 8 as four people, 1,000 times in all, one after another. They are saved from
    the reference queries, so no model is needed: a run of a saved answer fetches its data and does nothing else."""
    people = ["ana", "ben", "cho", "dia"]
    saved = Saved(Core(NoModel(), shared, permissions(), RULES), ADMIN)
    with admin() as db:
        wanted = {(name, who): reference(db, name, who) for name in CASES for who in people}
        db.execute("delete from culver.saved where name = any(%s)", [[f"speed: {name}" for name in CASES]])
    for name, (question, schema, query) in CASES.items():
        replies = [{"action": "fetch", "source": "database", "input": query.format(mine="true").replace("%%", "%")},
                   {"action": "answer", "output": wanted[name, "ana"], "evidence": ["e1"]}]
        result = Core(Scripted(replies), shared, permissions(), RULES).handle(Request(PEOPLE["ana"], question, schema, repeatable=True))
        saved.save(f"speed: {name}", result, schema, approved_by="dia")
    have = {key(r) for r in run.results}
    for n in range(1, SAVED_RUNS // len(wanted) + 1):
        for (name, who), want in wanted.items():
            if ("saved", n, f"{name} / {who}") in have:
                continue
            began = time.monotonic()
            result = saved.run(f"speed: {name}", PEOPLE[who])
            seconds = time.monotonic() - began
            run.add({"part": "saved", "round": n, "id": f"{name} / {who}", "seconds": round(seconds, 6), "status": result.status, "cost": 0.0,
                     "right": result.status == "answered" and result.output == want})


# --- numbers ----------------------------------------------------------------------------------------------------

def within_share(times, percent):
    """The shortest time within which this share of the requests was done."""
    return sorted(times)[-(-percent * len(times) // 100) - 1]


def p95_range(requests, value):
    """95% range of the p95. Whole questions are drawn, with all their rounds, because a question that is slow once is
    usually slow again: counting its rounds as separate evidence would make the range look too narrow."""
    by_question = defaultdict(list)
    for r in requests:
        by_question[r["id"]].append(value(r))
    groups, rnd = list(by_question.values()), random.Random(14)
    drawn = sorted(within_share([t for g in rnd.choices(groups, k=len(groups)) for t in g], 95) for _ in range(2000))
    return [drawn[49], drawn[1949]]


def seconds(request):
    return request["seconds"]


def own_seconds(request):
    return request["own_seconds"]


def in_service(call):
    """Seconds this call spent in the AI service, as the claude command reports it. None if it did not say."""
    return call["command"]["duration_api_ms"] / 1000 if call["command"] and call["command"]["duration_api_ms"] else None


def without_command(request):
    """The time left without what the claude command itself added to each call."""
    return request["seconds"] - sum(c["seconds"] - in_service(c) for c in request["calls"] if in_service(c))


def figures(requests, value=seconds):
    times = [value(r) for r in requests]
    return {"requests": len(times), "p50": within_share(times, 50), "p95": within_share(times, 95), "p95_range": p95_range(requests, value), "max": max(times)}


def split(requests, value=seconds):
    """The figures for all requests, by number of sources and by round."""
    groups = {"all": requests, "one source": [r for r in requests if r["sources"] == 1], "several sources": [r for r in requests if r["sources"] > 1]}
    for n in sorted({r["round"] for r in requests}):
        in_round = [r for r in requests if r["round"] == n]
        groups |= {f"round {n}": in_round, f"round {n}, one source": [r for r in in_round if r["sources"] == 1],
                   f"round {n}, several sources": [r for r in in_round if r["sources"] > 1]}
    return {name: figures(group, value) for name, group in groups.items() if group}


def failed(request):
    return request["status"] not in ("answered", "refused")


def failures(requests):
    return dict(Counter(r["status"] for r in requests if failed(r)))


def calls_to_ai(requests):
    calls = [c for r in requests for c in r["calls"]]
    out = {"per_request": len(calls) / len(requests), "requests_by_number_of_calls": dict(sorted(Counter(len(r["calls"]) for r in requests).items())),
           "seconds": {"p50": within_share([c["seconds"] for c in calls], 50), "p95": within_share([c["seconds"] for c in calls], 95), "max": max(c["seconds"] for c in calls)}}
    if told := [c for c in calls if in_service(c)]:
        for name, times in (("in_the_ai_service", [in_service(c) for c in told]), ("added_by_the_command", [c["seconds"] - in_service(c) for c in told])):
            out[name] = {"p50": within_share(times, 50), "p95": within_share(times, 95), "max": max(times)}
        out["turns_inside_the_command"] = dict(Counter(c["command"]["num_turns"] for c in told))
    return out


def marks(company, load, saved):
    """The pass marks of claim 14, word for word. A mark without measurements is not met."""
    p95 = lambda requests, value=seconds: within_share([math.inf if failed(r) else value(r) for r in requests], 95) if requests else None
    ratio = lambda a, b: math.inf if a == math.inf else a / b if a is not None and b else None
    rounds = [p95([r for r in company if r["round"] == n]) for n in sorted({r["round"] for r in company})]
    measured = [
        ("p95 of questions that need one source, seconds", 5, p95([r for r in company if r["sources"] == 1])),
        ("p95 of questions that need several, seconds", 8, p95([r for r in company if r["sources"] > 1])),
        ("p95 of the slowest round, times that of all rounds", 1.25, ratio(max(rounds, default=None), p95(company))),
        ("p95 with 20 at once, times that of one at a time", 1.5, ratio(p95(load), p95(company))),
        ("p95 of saved answers, seconds", 0.2, p95(saved)),
        ("p95 of our own share, seconds", 0.1, p95(company, own_seconds)),
    ]
    # JSON has no infinity, so a p95 that falls on a failed request is written as text
    return [{"mark": text, "at_most": limit, "measured": "a failed request" if value == math.inf else value, "met": value is not None and value <= limit}
            for text, limit, value in measured]


def shown(value):
    return "not measured" if value is None else value if isinstance(value, str) else format(value, ".3g")


def result(run):
    """Everything claim 14 reports about a run: (passed, summary, details)."""
    company, load, saved, public = (run.part(p) for p in ("company", "load", "saved", "public"))
    judged = marks(company, load, saved)
    questions = sum(len(f.wordings) for f in QUESTION_SETS[run.about["questions"]].FACTS)
    missing = {name: want - len(have) for name, want, have in (("one at a time", ROUNDS * questions, company), ("20 at once", ROUNDS * questions, load), ("saved answers", SAVED_RUNS, saved))
               if len(have) != want}
    direct = run.about["connection"] == CONNECTIONS["service"]
    details = {"run": {**run.about, "file": run.path.name}, "marks": judged, "missing": missing, "cost": run.cost()}
    for name, requests in (("one_at_a_time", company), ("twenty_at_once", load), ("public_set", public)):
        if requests:
            details[name] = {"seconds": split(requests), "our_own_share": split(requests, own_seconds), "calls_to_the_ai": calls_to_ai(requests),
                             "failures": failures(requests), "right": sum(r["right"] for r in requests), "requests": len(requests)}
            if not direct:
                details[name]["seconds_without_the_command"] = split(requests, without_command)
    if load:
        details["twenty_at_once"]["sent_while_19_others_ran"] = sum(r["under_way"] == AT_ONCE for r in load)
    if saved:
        details["saved_answers"] = {"seconds": figures(saved), "right": sum(r["right"] for r in saved), "calls_to_the_ai": NoModel.calls}
    fresh = run.about["questions"] not in USED_UP
    passed = direct and fresh and not missing and run.about["at_once"] == 1 and all(m["met"] for m in judged)
    notes = []
    if not direct:
        notes.append("not proven, measured through the command line")
    if not fresh:
        notes.append("not proven, these questions are used up")
    if missing:
        notes.append(f"not finished, missing {missing}")
    marked = "; ".join(f"{m['mark']}: {shown(m['measured'])} (at most {m['at_most']}, {'met' if m['met'] else 'not met'})" for m in judged)
    how_many = sum(map(failed, company + load))
    return passed, f"{'; '.join([*notes, marked])}; {how_many} of {len(company) + len(load)} requests failed; run: {run}", details


def show(details):
    line = lambda name, f: print(f"  {name:30} {f['requests']:5}  p50 {f['p50']:7.3f}  p95 {f['p95']:7.3f} ({f['p95_range'][0]:.3f} to {f['p95_range'][1]:.3f})  max {f['max']:7.3f}")
    for part in ("one_at_a_time", "twenty_at_once", "public_set"):
        if part not in details:
            continue
        d = details[part]
        print(f"\n{part.replace('_', ' ')}: {d['right']} of {d['requests']} right, failures {d['failures'] or 'none'}, seconds per request")
        for table in ("seconds", "seconds_without_the_command", "our_own_share"):
            for name, f in d.get(table, {}).items():
                if table == "seconds" or not name.startswith("round"):
                    line(name if table == "seconds" else f"{table.replace('_', ' ').removeprefix('seconds ')}, {name}", f)
        print("  calls to the AI:", json.dumps(d["calls_to_the_ai"], default=str))
    if "saved_answers" in details:
        print("\nsaved answers, seconds per run")
        line("all", details["saved_answers"]["seconds"])


def main():
    p = arguments(__doc__)
    p.add_argument("--no-load", action="store_true", help="leave out the part with 20 at once, which starts 20 claude commands on this computer")
    args = p.parse_args()
    lock = only_one()  # noqa: F841 (held until the end)
    with admin() as db:
        check(db, QUESTION_SETS[args.questions])
    run, facts = open_run(args), QUESTION_SETS[args.questions].FACTS
    one_at_a_time, load = company_asks("company", facts), [] if args.no_load else company_asks("load", facts)
    model, shared = prepare(run, one_at_a_time + load, args), sources(None, start_service())
    if model:
        read_ahead(run, shared, model, args.stop_at_usd)
        make_cores = lambda watch: {"company": company_core(shared, watch)}
        send(run, one_at_a_time, model, make_cores, 1, args.stop_at_usd)
        send(run, load, model, make_cores, AT_ONCE, args.stop_at_usd)
    repeat_saved(run, shared)
    passed, summary, details = result(run)
    show(details)
    print()
    report("14", passed, summary, file=f"14_questions_{args.questions}", **details)


if __name__ == "__main__":
    main()
