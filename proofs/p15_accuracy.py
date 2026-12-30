"""Claim 15: it is accurate, and steadily so.

    python -m proofs.company
    python -m proofs.p15_accuracy --through command --stop-at-usd 2     through the `claude` command
    python -m proofs.p15_accuracy --through service --stop-at-usd 2     straight to the AI service, needs ANTHROPIC_API_KEY

The 60 company questions in proofs/gate_questions.py are asked in 5 rounds, then 60 questions from the public set of
claim 9 in 3 rounds: drawn anew, without the 60 that claim 9 used. The public set must be in the cache folder, see
proofs/p9_public_questions.py. Every request is saved, and the same command goes on where a stopped run was. Claim 14
reads its requests from the same file, if they were sent one at a time. To save time, `--at-once 4` sends a few at
once and keeps them in a file of their own.

How it is counted, decided before the first run:
- The verdict on an answer is right or wrong. A refusal is right only for the questions about things the company has no
  information on, and wrong for all others. Public answers are judged by that set's own rules, as in claim 9.
- "Wrong but given as right" is an answer that was delivered and is wrong, as a share of all requests of both sets.
- The 95% ranges are Wilson ranges that count each question once. Asking the same question five times does not tell
  five times as much about how the product does on other questions.
"""
import csv
import random
from collections import Counter, defaultdict
from functools import partial

from backbone.core import Caller, Core, Request
from backbone.knowledge import Postgres
from backbone.permissions import Everyone
from proofs import p9_public_questions as public_set
from proofs.company import sources, start_service
from proofs.gate_questions import FACTS, check, plain
from proofs.live import admin
from proofs.p14_speed import ROUNDS, Ask, arguments, company_asks, company_core, only_one, open_run, prepare, send
from proofs.report import report

SEED, HOW_MANY, PUBLIC_ROUNDS = 15, 60, 3


# --- the public set ---------------------------------------------------------------------------------------------

def draw():
    used = {(c["db_name"], c["question"]) for c in public_set.draw()}
    with open(public_set.QUESTIONS, newline="") as f:
        fresh = [c for c in csv.DictReader(f) if (c["db_name"], c["question"]) not in used]
    return random.Random(SEED).sample(fresh, HOW_MANY)


def public_verdict(case, compare, variants, result):
    """Judge right after the answer, because some of the data counts back from the day it was loaded."""
    cited = [e["ref"].removeprefix("database: ") for e in result.evidence]
    run = {"database": case["db_name"], "category": case["query_category"], "question": case["question"], "reference": case["query"],
           "status": result.status, "reason": result.reason, "sql": cited[-1] if cited else None}
    try:
        public_set.judge(run, compare, variants)
    except Exception as e:  # claim 9 also counts an error while judging as wrong
        run |= {"correct": False, "why": f"judging failed: {type(e).__name__}: {e}"[:300]}
    return {"question": case["question"], "database": case["db_name"], "sources": 1, "sql": run["sql"], "right": run["correct"],
            "reference_is_empty": run.get("reference_is_empty"), "why": run.get("why")}


def public_asks(cases):
    compare, variants = public_set.official_rules()
    asks = []
    for n in range(1, PUBLIC_ROUNDS + 1):
        one_round = [Ask("public", n, f"public {i}", case["db_name"], Request(Caller("analyst"), public_set.ASK.format(**case), public_set.FORM),
                         partial(public_verdict, case, compare, variants)) for i, case in enumerate(cases, 1)]
        random.Random(f"public {n}").shuffle(one_round)
        asks += one_round
    return asks


def public_sources(cases):
    names = sorted({c["db_name"] for c in cases})
    public_set.load(names)
    return {n: Postgres(public_set.login("reader", n), name="database", notes=public_set.column_notes(n), guarded=False) for n in names}


# --- numbers ----------------------------------------------------------------------------------------------------

def wilson(share, n):
    """95% range for a share that was seen in n questions."""
    z = 1.96
    middle, spread = share + z * z / (2 * n), z * (share * (1 - share) / n + z * z / (4 * n * n)) ** .5
    return [(middle - spread) / (1 + z * z / n), (middle + spread) / (1 + z * z / n)]


def share_right(requests):
    right, questions = sum(r["right"] for r in requests), len({r["id"] for r in requests})
    return {"right": right, "requests": len(requests), "share": right / len(requests), "range": wilson(right / len(requests), questions)}


def wrong_as_right(requests):
    return [r for r in requests if r["status"] == "answered" and not r["right"]]


def by_question(requests):
    groups = defaultdict(list)
    for r in sorted(requests, key=lambda r: r["round"]):
        groups[r["part"], r["id"]].append(r)
    return groups


def changed(requests):
    """Questions that were right in some rounds and wrong in others, with the verdict of each round."""
    return {name: [r["right"] for r in rs] for (_, name), rs in by_question(requests).items() if len({r["right"] for r in rs}) > 1}


def answer(request):
    return plain(request["output"]) if request["status"] == "answered" else request["status"]


def wordings_differ(company):
    """Facts whose two wordings got different answers in the same round, with the rounds and both answers."""
    pairs = defaultdict(list)
    for r in sorted(company, key=lambda r: (r["round"], r["id"])):
        pairs[r["fact"], r["round"]].append(r)
    out = defaultdict(list)
    for (fact, n), pair in pairs.items():
        if len({str(answer(r)) for r in pair}) > 1:
            out[fact].append({"round": n, "answers": [r["output"] if r["status"] == "answered" else r["status"] for r in pair]})
    return dict(out)


def refusals(requests):
    """Refusals that were right, and those that withheld an answer the person could have had."""
    refused = [r for r in requests if r["status"] == "refused"]
    return {"right": sum(r["right"] for r in refused), "wrong": sum(not r["right"] for r in refused), "wrong_ones": dict(Counter(r["id"] for r in refused if not r["right"]))}


def marks(company, public):
    """The pass marks of claim 15, word for word. A mark without measurements is not met."""
    share = lambda requests: sum(r["right"] for r in requests) / len(requests) if requests else None
    everything = company + public
    questions = by_question(everything).values()
    same = sum(len({r["right"] for r in rs}) == 1 for rs in questions)
    rounds = [share([r for r in company if r["round"] == n]) for n in sorted({r["round"] for r in company})]
    measured = [
        ("company: share right", "at least", .95, share(company)),
        ("company: share right in the worst round", "at least", .92, min(rounds, default=None)),
        ("public: share right", "at least", .90, share(public)),
        ("questions with the same verdict in every round", "at least", .95, same / len(questions) if company and public else None),
        ("wrong but given as right", "at most", .02, len(wrong_as_right(everything)) / len(everything) if company and public else None),
    ]
    return [{"mark": text, "limit": f"{word} {limit:.0%}", "measured": value,
             "met": value is not None and (value >= limit if word == "at least" else value <= limit)} for text, word, limit, value in measured]


def result(run):
    """Everything claim 15 reports about a run: (passed, summary, details)."""
    company, public = run.part("company"), run.part("public")
    judged = marks(company, public)
    details = {"run": {**run.about, "file": run.path.name}, "marks": judged, "cost": run.cost()}
    for name, requests, rounds in (("company", company, ROUNDS), ("public", public, PUBLIC_ROUNDS)):
        if not requests:
            continue
        silent = wrong_as_right(requests)
        details[name] = {"overall": share_right(requests), "rounds": [share_right([r for r in requests if r["round"] == n]) for n in range(1, rounds + 1) if any(r["round"] == n for r in requests)],
                         "changed_between_rounds": changed(requests), "refusals": refusals(requests), "statuses": dict(Counter(r["status"] for r in requests)),
                         "wrong_but_given_as_right": len(silent),
                         "wrong_answers": [{k: r.get(k) for k in ("id", "round", "question", "status", "output", "want", "sql", "why", "reason") if r.get(k) is not None} for r in requests if not r["right"]]}
    if company:
        details["wordings_with_different_answers"] = wordings_differ(company)
    if public:  # any query that finds nothing matches these, so they prove less than the others
        details["public"]["right_on_empty_reference"] = sum(r["right"] and bool(r["reference_is_empty"]) for r in public)
    wanted = {"company": ROUNDS * sum(len(f.wordings) for f in FACTS), "public": PUBLIC_ROUNDS * HOW_MANY}
    missing = {name: wanted[name] - len(have) for name, have in (("company", company), ("public", public)) if len(have) != wanted[name]}
    text = "; ".join(f"{m['mark']}: {'not measured' if m['measured'] is None else format(m['measured'], '.1%')} ({m['limit']}, {'met' if m['met'] else 'not met'})" for m in judged)
    return not missing and all(m["met"] for m in judged), (f"not finished, missing {missing}; " if missing else "") + f"{text}; run: {run}", details


def show(details):
    for name in ("company", "public"):
        if name not in details:
            continue
        d = details[name]
        print(f"\n{name}: what each request ended as: {d['statuses']}")
        for label, s in [("overall", d["overall"]), *((f"round {n}", s) for n, s in enumerate(d["rounds"], 1))]:
            print(f"  {label:10} {s['right']:3} of {s['requests']:3} right, {s['share']:6.1%} (95% range {s['range'][0]:.1%} to {s['range'][1]:.1%})")
        print(f"  wrong but given as right: {d['wrong_but_given_as_right']}; refusals: {d['refusals']}")
        print(f"  verdict changed between rounds: {d['changed_between_rounds'] or 'never'}")
        for r in d["wrong_answers"]:
            print("   ", r)
    print("\nfacts whose two wordings got different answers:", details.get("wordings_with_different_answers") or "none")


def main():
    p = arguments(__doc__)
    p.add_argument("--at-once", type=int, default=1, help="how many requests to send at the same time")
    args = p.parse_args()
    lock = only_one()  # noqa: F841 (held until the end)
    public_set.check_files()
    with admin() as db:
        check(db)
    run, cases = open_run(args, args.at_once), draw()
    company, public = company_asks("company"), public_asks(cases)
    if model := prepare(run, company + public, args):
        shared, databases = sources(None, start_service()), public_sources(cases)
        make_cores = lambda watch: {"company": company_core(shared, watch), **{n: Core(watch, [source], Everyone()) for n, source in databases.items()}}
        send(run, company, model, make_cores, args.at_once, args.stop_at_usd)
        send(run, public, model, make_cores, args.at_once, args.stop_at_usd)
    passed, summary, details = result(run)
    show(details)
    print()
    report("15", passed, summary, **details)


if __name__ == "__main__":
    main()
