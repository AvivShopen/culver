"""The limits hold whatever goes wrong: calls that get dearer, fail or never end, and slow parts around the model."""
import time

import pytest

from backbone.core import Caller, Core, Item, Limits, ModelError, Request, SourceError
from backbone.models import Scripted
from backbone.permissions import Everyone

FETCH = {"action": "fetch", "source": "facts", "input": "x"}


class Facts:
    name = "facts"

    def describe(self, caller, allow):
        return "facts"

    def fetch(self, caller, text, allow):
        return [Item("facts: x", "four")]


class Priced:
    """Charges the given prices, and knows beforehand what the next call can cost."""

    def __init__(self, *prices):
        self.prices, self.spent, self.given = list(prices), 0.0, []

    def most(self, system, transcript, schema):
        return self.prices[0]

    def next(self, system, transcript, schema, most):
        self.given.append(most)
        cost = min(self.prices.pop(0), most)  # a real model is cut off when the money is used up
        self.spent += cost
        return FETCH, cost


def ask(model, *sources, permissions=None, **limits):
    return Core(model, sources or [Facts()], permissions or Everyone()).handle(Request(Caller("a"), "q", limits=Limits(**limits)))


@pytest.mark.parametrize("prices", [(.03, .03, .06, .1), (.01, .02, .04, .08, .16), (.4, .4), (.1, .1)])
def test_a_model_that_knows_its_price_never_passes_the_limit(prices):
    model = Priced(*prices, 1, 1)
    r = ask(model, cost_usd=.1, steps=50)
    assert r.status == "limit" and model.spent == pytest.approx(r.cost_usd) and r.cost_usd <= .1 + 1e-9
    assert all(given <= .1 for given in model.given)


def test_fetches_side_by_side_share_the_money():
    class Dear(Facts):
        paid = 0

        def most(self, caller, text):
            return .04

        def fetch(self, caller, text, allow):
            time.sleep(.05)
            Dear.paid += 1
            return [Item(f"facts: {text}", "four", cost=.04)]

    model = Scripted([{"action": "fetch", "fetches": [{"source": "facts", "input": t} for t in "abcd"]}])
    r = ask(model, Dear(), cost_usd=.1)
    assert (r.status, Dear.paid, r.cost_usd, len(r.steps)) == ("limit", 2, .08, 2)  # what was found is kept


def test_a_model_that_does_not_know_its_price_passes_the_limit_at_most_once():
    class Unknown:
        spent, prices = 0.0, [.03, .03, .06, .1]

        def next(self, *a):
            self.spent += self.prices[0]
            return FETCH, self.prices.pop(0)

    model = Unknown()
    r = ask(model, cost_usd=.1, steps=50)
    assert r.status == "limit" and r.cost_usd == pytest.approx(model.spent) == pytest.approx(.12)


def test_a_call_that_is_cut_off_by_the_time_limit_counts_at_its_most():
    class Hangs(Priced):
        def next(self, *a):
            time.sleep(1)

    r = ask(Hangs(.05), seconds=.2)
    assert r.status == "limit" and r.cost_usd == pytest.approx(.05)


@pytest.mark.parametrize(("error", "cost"), [(ModelError("declined", cost=.02), .02), (RuntimeError("lost"), .05)])
def test_a_model_that_fails_after_spending_is_counted(error, cost):
    class Fails(Priced):
        def next(self, *a):
            raise error

    r = ask(Fails(.05))
    assert r.status == "model_error" and r.cost_usd == pytest.approx(cost)


@pytest.mark.parametrize("error", [SourceError("unreadable", cost=.05), RuntimeError("bad reply after paying")])
def test_a_source_that_fails_after_spending_is_counted(error):
    class Eyes(Facts):
        spent = 0.0

        def most(self, caller, text):
            return .05

        def fetch(self, caller, text, allow):
            self.spent += .05
            raise error

    eyes = Eyes()
    r = ask(Scripted([FETCH] * 9), eyes, cost_usd=.1)
    assert r.status == "limit" and r.cost_usd == pytest.approx(eyes.spent) == pytest.approx(.1)


class SlowPermissions(Everyone):
    def allowed(self, *a):
        time.sleep(.1)
        return True


class SlowDescription(Facts):
    def describe(self, caller, allow):
        time.sleep(2)
        return "facts"


@pytest.mark.parametrize(("sources", "permissions"), [([type("F", (Facts,), {"name": f"f{i}"})() for i in range(20)], SlowPermissions()),
                                                      ([SlowDescription()], Everyone())])
def test_what_happens_before_the_model_is_on_the_clock(sources, permissions):
    start = time.monotonic()
    r = ask(Scripted([{"action": "refuse"}]), *sources, permissions=permissions, seconds=.3)
    assert r.status == "limit" and time.monotonic() - start < .7


def test_a_check_of_the_request_is_on_the_clock():
    start = time.monotonic()
    core = Core(Scripted([FETCH, {"action": "answer", "output": "x", "evidence": ["e1"]}]), [Facts()], Everyone())
    r = core.handle(Request(Caller("a"), "q", limits=Limits(seconds=.3), checks=(lambda output: time.sleep(2),)))
    assert r.status == "limit" and r.output is None and time.monotonic() - start < .7


def test_work_that_comes_back_too_late_starts_nothing_new():
    calls = []

    class Late:
        def next(self, *a):
            calls.append(1)
            time.sleep(.3)
            return FETCH, 0

    r = ask(Late(), seconds=.1)
    time.sleep(.5)
    assert r.status == "limit" and r.steps == [] and len(calls) == 1
