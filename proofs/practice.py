"""Practice, not proof: ask every used-up question once, and see how fast, how right and how dear the answers are.

    python -m proofs.company
    python -m proofs.practice --through service --effort low none --stop-at-usd 1      needs ANTHROPIC_API_KEY
    python -m proofs.practice --through command --effort low --stop-at-usd 1           through the `claude` command

The product was made faster and more accurate with these 180 questions in view, so no result with them proves a claim.
Practice shows which version or setting is worth a real test, and new questions are kept for that one. Every request is
saved, and the same command goes on where a stopped one was. A changed version of the product starts anew.

If the service holds back calls because of the limits of your account, the times say nothing. You are told, and can try
again with a lower --at-once.
"""
import argparse
import logging
import os
import random
from functools import partial

from culver.core import Request
from proofs import p14_speed as speed
from proofs.company import PEOPLE, sources, start_service
from proofs.gate_questions import check
from proofs.live import CHEAP, admin
from proofs.report import OUT


def asks():
    """Every question of every used-up set, once, in an order that is the same each time."""
    found = [speed.Ask(f"set {n}", 1, f"{fact.id} / {i}", "company", Request(PEOPLE[fact.who], words, fact.form), partial(speed.company_verdict, fact, words))
             for n in sorted(speed.USED_UP) for fact in speed.QUESTION_SETS[n].FACTS for i, words in enumerate(fact.wordings, 1)]
    random.Random("practice").shuffle(found)
    return found


class HeldBack(logging.Handler):
    """Counts how often the model service told us to wait."""
    times = 0

    def emit(self, record):
        self.times += 1


def show(run, held_back):
    """What a run came to, in a few lines."""
    requests, taken = [r for r in run.results if r["part"] != "pictures"], speed.seconds if run.about["connection"] == speed.CONNECTIONS["service"] else speed.without_command
    silent = [r for r in requests if r["status"] == "answered" and not r["right"]]
    print(f"\neffort {run.about['effort']}: {sum(r['right'] for r in requests)} of {len(requests)} right, {len(silent)} wrong but given as right, "
          f"{speed.calls_to_ai(requests)['per_request']:.2f} calls to the AI per request, ${1000 * run.cost() / len(requests):.2f} for 1,000 requests")
    for name in ("one source", "several sources"):
        f = speed.split(requests, taken)[name]
        print(f"  {name:16} half of them within {f['p50']:4.1f} s, 95 of 100 within {f['p95']:4.1f} s (range {f['p95_range'][0]:.1f} to {f['p95_range'][1]:.1f})")
    if taken is speed.without_command:
        print("  an estimate: what the claude command itself added is taken off")
    if held_back:
        print(f"  THE TIMES ARE TOO LONG: the service held back {held_back} calls. Try again with a lower --at-once than {run.about['at_once']}")
    for r in requests:
        if not r["right"]:
            print(f"  not right: {r['part']}, {r['id']}: {r['status']}, {str(r['output'] or r['reason'])[:100]}")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--through", choices=speed.CONNECTIONS, required=True, help="the AI service itself (needs ANTHROPIC_API_KEY) or the claude command")
    p.add_argument("--effort", nargs="+", default=["low"], help="how much the model may think; each one named gets a run of its own (default: low)")
    p.add_argument("--stop-at-usd", type=float, required=True, help="the most that each run may cost")
    p.add_argument("--at-once", type=int, default=4, help="how many requests to send at the same time (default: 4)")
    p.add_argument("--model", default=CHEAP)
    args = p.parse_args()
    lock = speed.only_one()  # noqa: F841 (held until the end)
    with admin() as db:
        for n in speed.USED_UP:
            check(db, speed.QUESTION_SETS[n])
    service, runs = start_service(), []
    waits = HeldBack()
    logging.getLogger("culver.models.claude").addHandler(waits)
    for effort in args.effort:
        path = os.path.join(OUT, f"practice_{args.through}_{effort}_{args.at_once}_at_once_{speed.code_version()}.jsonl")
        run = speed.Run(path, questions="used up", connection=speed.CONNECTIONS[args.through], model=args.model, effort=effort, at_once=args.at_once, code=speed.code_version())
        waits.times = 0
        if model := speed.prepare(run, asks(), argparse.Namespace(**{**vars(args), "effort": effort})):
            shared = sources(None, service)
            speed.read_ahead(run, shared, model, args.stop_at_usd)
            speed.send(run, asks(), model, lambda watch, shared=shared: {"company": speed.company_core(shared, watch)}, args.at_once, args.stop_at_usd)
        runs.append((run, waits.times))
    for run, held_back in runs:
        show(run, held_back)


if __name__ == "__main__":
    main()
