"""Claim 7a: a ten-step job done by a small model, with and without a check on each step.

Each step reads one invoice written as untidy prose. The check knows nothing about the right answer:
it only asks whether the lines add up to the total that the invoice states.

  python -m proofs.p7a_steps            the proof
  python -m proofs.p7a_steps pilot      ten other invoices without checks, to see how hard they are
"""
import random
import re
import sys

from backbone.core import Caller, Core, Item, Limits, Request, SourceError
from backbone.permissions import Everyone
from proofs.p1_models import OPEN_MODELS, open_model
from proofs.report import report

MODEL, STEPS, JOBS = "llama", 10, 2  # twenty invoices already take about half an hour on an ordinary processor
ARTICLES = {"PMP-1": "harbor pumps", "PMP-2": "deep pumps", "VLV-1": "gate valves", "VLV-2": "check valves",
            "HOS-1": "suction hoses", "HOS-2": "fire hoses", "SEA-1": "seal kits", "CHM-1": "descaler cans",
            "PMP-3": "garden pumps", "VLV-3": "ball valves", "HOS-3": "drain hoses", "SEA-2": "gaskets",
            "CHM-2": "grease tubes", "FLT-1": "sand filters", "FLT-2": "spare filters", "CLP-1": "hose clamps"}
LINES = (8, 12)  # with 3 to 5 lines, the model made no mistake that a check could have caught
WORDS = dict(enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2))
WHOLE = {"type": "integer"}
FORM = {"type": "object", "required": ["lines", "total_cents"], "additionalProperties": False, "properties": {
    "lines": {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["sku", "pieces", "cents_each"], "additionalProperties": False,
        "properties": {"sku": {"type": "string"}, "pieces": WHOLE, "cents_each": WHOLE}}},
    "total_cents": WHOLE}}


def euros(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def spoken(cents):
    return f"{cents // 100} euros and {cents % 100} cents"


def invoice(rnd, number):
    """The text of one invoice, and what a careful reader would take from it."""
    lines = [{"sku": s, "pieces": rnd.randint(2, 40), "cents_each": rnd.randint(150, 9900)} for s in rnd.sample(list(ARTICLES), rnd.randint(*LINES))]
    total = sum(x["pieces"] * x["cents_each"] for x in lines)
    said = []
    for x in lines:
        n, sku, name, price = x["pieces"], x["sku"], ARTICLES[x["sku"]], x["cents_each"]
        said.append(rnd.choice([
            f"You got {WORDS.get(n, n)} of the {name} ({sku}), {euros(price)} apiece.",
            f"The {name}, {sku}, went out as well: {n} pieces at {euros(price)} euros each.",
            f"Then {sku} x{n} @ {euros(price)}.",
            f"For {sku} we charge {spoken(price)} a piece, and you took {WORDS.get(n, n)}.",
            f"We packed {n} {name} too, that is {sku}, last year still {euros(price + rnd.randint(20, 300))} but now {euros(price)} each.",
            f"{sku} at {euros(price)}: you ordered {n + rnd.randint(1, 9)}, we only had {n} of the {name}, so {n} is what you pay.",
        ]))
    text = " ".join([
        f"Invoice {number}, your order {rnd.randint(2000, 9000)} of {rnd.randint(1, 28)} {rnd.choice(['March', 'May', 'October'])}.",
        rnd.choice(["Thanks for calling on Monday.", "Sorry this comes a week late.", f"The van left at {rnd.randint(6, 11)}.30."]),
        *said,
        rnd.choice([f"All together that makes {euros(total)} euros", f"Please pay {euros(total)} euros in total", f"The sum is {spoken(total)}"])
        + f" within {rnd.choice([14, 30])} days."])
    return text, {"lines": lines, "total_cents": total}


class Invoices:
    name = "invoices"

    def __init__(self, texts):
        self.texts = texts

    def describe(self, caller, allow):
        return "Invoices we received. Input: the number of one invoice."

    def fetch(self, caller, text, allow):
        number = re.search(r"\d+", text)
        if not number or int(number[0]) not in self.texts:
            raise SourceError("there is no invoice with that number")
        return [Item(f"invoices: {number[0]}", self.texts[int(number[0])])]


class Recorder:
    """Passes everything on to a model and keeps the first answer it gives."""

    def __init__(self, model):
        self.model, self.first = model, None

    def __getattr__(self, name):  # such as most(), if the model has it
        return getattr(self.model, name)

    def next(self, *args):
        reply, cost = self.model.next(*args)
        if self.first is None and reply.get("action") == "answer":
            self.first = reply.get("output")
        return reply, cost


def adds_up(output):
    lines = sum(x["pieces"] * x["cents_each"] for x in output["lines"])
    if lines != output["total_cents"]:
        return f"the lines add up to {lines} cents, but total_cents is {output['total_cents']}, so at least one number is wrong"


def right(got, want):
    try:
        key = lambda out: (sorted((x["sku"].strip().upper(), x["pieces"], x["cents_each"]) for x in out["lines"]), out["total_cents"])
        return key(got) == key(want)
    except (TypeError, KeyError, AttributeError):  # no answer, or not in the form asked for
        return False


def step(model, number, texts, want, checks, corrections):
    recorder = Recorder(model)
    question = f"Read invoice {number} and list its lines and its total. Write every amount in cents: 12.50 euros is 1250."
    r = Core(recorder, [Invoices(texts)], Everyone()).handle(
        Request(Caller("ana"), question, FORM, Limits(seconds=1800, corrections=corrections), checks))
    done = {"invoice": number, "first_right": right(recorder.first, want), "right": r.status == "answered" and right(r.output, want),
            "status": r.status, "reason": r.reason, "calls": r.model_calls, "seconds": r.seconds,
            "first": recorder.first, "got": r.output, "want": want, "text": texts[number]}
    print(number, done["first_right"], done["right"], r.status, r.model_calls, "calls", r.seconds, "s", r.reason[:150], flush=True)
    return done


def main(pilot):
    rnd, count = random.Random(1 if pilot else 7), STEPS if pilot else STEPS * JOBS
    made = {n: invoice(rnd, n) for n in range(101, 101 + count)}
    texts = {n: text for n, (text, _) in made.items()}
    with open_model(MODEL) as model:
        steps = [step(model, n, texts, want, () if pilot else (adds_up,), 0 if pilot else 2) for n, (_, want) in made.items()]
    if pilot:
        for s in steps:
            print(s["text"], "\n  got ", s["first"], "\n  want", s["want"])
        return
    share, jobs, expected = {}, {}, {}
    for arm, field in (("without", "first_right"), ("with", "right")):
        share[arm] = sum(s[field] for s in steps) / count
        jobs[arm] = sum(all(s[field] for s in steps[j:j + STEPS]) for j in range(0, count, STEPS))
        expected[arm] = share[arm] ** STEPS
    slipped = sum(s["status"] == "answered" and not s["right"] for s in steps)
    report("7a", share["with"] >= .9 and (jobs["with"] - jobs["without"]) / JOBS >= .2,
           f"{OPEN_MODELS[MODEL]}, {count} steps: {share['without']:.0%} right without checks, {share['with']:.0%} with; "
           f"whole {STEPS}-step jobs {jobs['without']} of {JOBS} without, {jobs['with']} of {JOBS} with "
           f"(expected from the step score: {expected['without']:.0%} and {expected['with']:.0%}); "
           f"{slipped} wrong steps passed the check; {sum(s['seconds'] for s in steps) / count:.0f} s per step with checks",
           steps_right=share, jobs_right=jobs, jobs_expected=expected, runs=steps)


if __name__ == "__main__":
    main("pilot" in sys.argv[1:])
