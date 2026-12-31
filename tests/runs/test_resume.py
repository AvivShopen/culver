"""Resuming a run: never with more than the person may see today, never twice, never for free."""
import threading
import time
from dataclasses import replace

import psycopg
import pytest

from culver.budget import Stop
from culver.core import Caller, Core, Item, Limits, Request, SourceError
from culver.permissions import Everyone, RuleFile
from culver.runs import Attempt, Store

ANA = Caller("ana", {"region": "north", "groups": ["hr"]})
ASKED = Request(ANA, "pay overview")


class Papers:
    """Leaves the question who may read what to the permission system."""
    name = "papers"

    def __init__(self):
        self.reads = 0

    def describe(self, caller, allow):
        return "papers"

    def fetch(self, caller, text, allow):
        self.reads += 1
        return [Item(f"papers: {text}", f"content of {text}")] if allow("read", {"type": "document", "id": text}) else []


class Table(Papers):
    """Decides by itself what a person sees, as a database does."""
    name, hidden = "table", ()

    def fetch(self, caller, text, allow):
        self.reads += 1
        return [Item(f"table: {text}", "nothing" if caller.id in self.hidden else f"rows of {text}")]


def fetch(source, text):
    return {"action": "fetch", "source": source, "input": text}


ANSWER = {"action": "answer", "output": "done", "evidence": ["e1"]}
REFUSE = {"action": "refuse", "reason": "no"}


class Model:
    """Gives these replies, then fails, as if the process had died."""

    def __init__(self, *replies, cost=0.0):
        self.replies, self.cost, self.read = list(replies), cost, []

    def next(self, system, transcript, schema):
        self.read.append(transcript)
        if not self.replies:
            raise RuntimeError("the process dies here")
        return self.replies.pop(0), self.cost


@pytest.fixture
def setup(company):
    """A store, two sources, and a way to start and resume a run on them."""
    class Setup:
        store, papers, table = Store(company.ADMIN), Papers(), Table()

        def go(self, model, run_id=None, permissions=None, req=ASKED, store=None):
            return Core(model, [self.papers, self.table], permissions or Everyone(), store=store or self.store).handle(req, run_id)

        def steps(self, run_id):
            return self.store.db.execute("select count(*) from culver.steps where run_id = %s", [run_id]).fetchone()[0]

    return Setup()


def grants(*papers):
    return RuleFile([{"groups": ["hr"], "action": "use", "type": "source", "ids": ["*"]},
                     {"groups": ["hr"], "action": "read", "type": "document", "ids": list(papers)}])


def test_a_run_goes_on_where_it_stopped(setup):
    first = setup.go(Model(fetch("papers", "bands"), fetch("table", "salaries")))
    assert first.status == "model_error" and len(first.steps) == 2
    model = Model({**ANSWER, "evidence": ["e1", "e2"]})
    r = setup.go(model, first.run_id)
    assert r.status == "answered" and [e["ref"] for e in r.evidence] == ["papers: bands", "table: salaries"]
    assert len(model.read) == 1 and setup.papers.reads == 1  # nothing asked or fetched again
    assert setup.table.reads == 2  # except to see that the table still shows this person the same


def test_a_step_is_dropped_when_the_permission_system_says_no_today(setup):
    first = setup.go(Model(fetch("papers", "canteen"), fetch("papers", "bands"), fetch("papers", "canteen")), permissions=grants("canteen", "bands"))
    model = Model(REFUSE)
    r = setup.go(model, first.run_id, grants("canteen"))
    assert "content of canteen" in model.read[0] and "content of bands" not in model.read[0]
    assert len(r.steps) == 1 and setup.steps(first.run_id) == 1  # also what was fetched after it, knowing what it said


def test_a_step_is_dropped_when_the_source_shows_something_else_today(setup):
    first = setup.go(Model(fetch("table", "salaries")))
    setup.table.hidden = ("ana",)
    model = Model(REFUSE)
    setup.go(model, first.run_id)
    assert "rows of salaries" not in model.read[0] and setup.steps(first.run_id) == 0


def test_a_step_is_dropped_when_the_whole_source_is_taken_away(setup):
    first = setup.go(Model(fetch("papers", "bands"), fetch("table", "salaries")))
    model = Model(REFUSE)
    setup.go(model, first.run_id, RuleFile([]))
    assert "content of bands" not in model.read[0] and "rows of salaries" not in model.read[0]


def test_what_a_source_refused_is_checked_again_too(setup):
    first = setup.go(Model(fetch("nowhere", "x")))
    assert first.steps[0]["kind"] == "problem"
    assert len(setup.go(Model(REFUSE), first.run_id).steps) == 1


@pytest.mark.parametrize("claims", [{}, {"region": "north", "groups": []}, {"region": "south", "groups": ["hr"]}])
def test_a_run_is_not_resumed_when_what_is_known_about_the_person_changed(setup, claims):
    first = setup.go(Model(fetch("papers", "bands")))
    with pytest.raises(PermissionError):
        setup.go(Model(ANSWER), first.run_id, req=replace(ASKED, caller=Caller("ana", claims)))


def test_a_finished_run_is_never_reopened(setup):
    first = setup.go(Model(fetch("papers", "bands"), ANSWER))
    with pytest.raises(ValueError, match="finished"):
        setup.go(Model({**ANSWER, "output": "other"}), first.run_id)
    stored = setup.store.db.execute("select status, result->>'output' from culver.runs where id = %s", [first.run_id]).fetchone()
    assert stored == ("answered", "done")


def test_an_unknown_run_is_refused(setup):
    with pytest.raises(PermissionError):
        setup.go(Model(ANSWER), "no such run\0")


def test_only_the_newest_of_two_attempts_goes_on(setup, company):
    run_id = setup.go(Model(fetch("papers", "bands"))).run_id
    started, results = threading.Event(), {}

    class Slow(Model):
        def next(self, *a):
            started.set()
            time.sleep(.4)
            return super().next(*a)

    def older():
        results["older"] = setup.go(Slow(fetch("papers", "older"), ANSWER, cost=.01), run_id, store=Store(company.ADMIN))

    thread = threading.Thread(target=older)
    thread.start()
    started.wait()
    newer = setup.go(Model(fetch("papers", "newer"), ANSWER, cost=.02), run_id)
    thread.join()
    assert newer.status == "answered" and results["older"].status == "refused"
    inputs = [s for s, in setup.store.db.execute("select step->>'input' from culver.steps where run_id = %s order by n", [run_id])]
    assert inputs == ["bands", "newer"]
    spent = setup.store.db.execute("select sum(spent) from culver.attempts where run_id = %s", [run_id]).fetchone()[0]
    assert spent == pytest.approx(.05)  # what the older one had already started is not forgotten


def test_many_attempts_at_once_give_one_answer(setup, company):
    run_id = setup.go(Model(fetch("papers", "bands"))).run_id
    results, together = [], threading.Barrier(6)

    class Slow(Model):
        def next(self, *a):
            time.sleep(.2)
            return super().next(*a)

    def resume():
        store = Store(company.ADMIN)
        together.wait()
        try:
            results.append(setup.go(Slow(fetch("papers", "more"), ANSWER), run_id, store=store).status)
        except ValueError:  # came only when another one had finished
            results.append("refused")

    threads = [threading.Thread(target=resume) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["answered"] + ["refused"] * 5 and setup.steps(run_id) == 2


def test_the_cost_limit_holds_for_all_attempts_together(setup):
    req, run_id, spent = replace(ASKED, limits=Limits(cost_usd=.1, steps=50)), None, 0.0

    class Priced(Model):
        def most(self, *a):
            return self.cost

        def next(self, system, transcript, schema, most):
            return super().next(system, transcript, schema)

    for _ in range(5):
        model = Priced(fetch("papers", "a"), fetch("papers", "b"), cost=.02)
        r = setup.go(model, run_id, req=req)
        run_id, spent = r.run_id, spent + .02 * len(model.read)  # the call that failed did not say what it cost
        if r.status == "limit":
            break
    assert r.status == "limit" and r.cost_usd == pytest.approx(spent) == pytest.approx(.1)


def test_money_set_aside_when_a_process_died_stays_spent(setup):
    attempt = setup.store.open(None, ASKED)
    attempt.spend(.2, 1.0)  # and then the process is gone, so this is never settled
    model = Model(ANSWER, cost=.1)
    model.most = lambda *a: .1
    model.next = lambda system, transcript, schema, most: ({**REFUSE, "reason": str(round(most, 6))}, 0.0)
    r = setup.go(model, attempt.run_id)
    assert r.reason == "0.05" and r.cost_usd == pytest.approx(.2) and r.seconds >= 1


def test_time_counts_when_a_model_that_costs_nothing_keeps_failing(setup):
    class Slow(Model):
        def next(self, *args):
            time.sleep(.1)
            return super().next(*args)

    run_id, statuses = None, []
    for _ in range(6):
        r = setup.go(Slow(), run_id, req=replace(ASKED, limits=Limits(seconds=.3)))
        run_id, statuses = r.run_id, [*statuses, r.status]
    assert "limit" in statuses[:4] and statuses[0] == "model_error"


def test_the_step_and_time_limits_hold_for_all_attempts_together(setup):
    first = setup.go(Model(*[fetch("papers", "a")] * 3))
    r = setup.go(Model(*[fetch("papers", "b")] * 9), first.run_id, req=replace(ASKED, limits=Limits(steps=5)))
    assert r.status == "limit" and len(r.steps) == 5
    attempt = setup.store.open(None, ASKED)
    attempt.add(1, setup.go(Model(fetch("papers", "a"))).steps[0], 200.0)
    assert setup.go(Model(ANSWER), attempt.run_id).status == "limit"


def test_bad_answers_from_before_count_too(setup):
    bad = {**ANSWER, "evidence": []}
    first = setup.go(Model(bad, bad))
    r = setup.go(Model(bad, bad, bad, bad), first.run_id)
    assert r.status == "unsupported" and r.model_calls == 1


@pytest.mark.parametrize("quoting", [{**ANSWER, "output": "They plan the secret plan", "evidence": []}, fetch("table", "like 'secret plan'"),
                                     fetch("nowhere", "secret plan")])
def test_what_the_model_wrote_is_forgotten_when_a_title_it_saw_is_out_of_bounds(setup, quoting):
    """The model can have used the title of a document that only the description had shown."""
    setup.papers.describe = lambda caller, allow: "papers: secret plan" if allow("read", {"type": "document", "id": "plan"}) else "papers"
    first = setup.go(Model(fetch("papers", "canteen")), permissions=grants("canteen"))
    second = setup.go(Model(quoting), first.run_id, grants("canteen", "plan"))  # by now this person may read it
    same, less = Model(), Model(REFUSE)
    setup.go(same, second.run_id, grants("canteen", "plan"))
    setup.go(less, second.run_id, grants("canteen"))
    assert "secret plan" in same.read[0] and "secret plan" not in less.read[0] and "content of canteen" in less.read[0]


def test_a_description_that_changes_costs_no_finished_step(setup):
    setup.table.describe = lambda caller, allow: f"table with {setup.table.reads} rows"
    first = setup.go(Model({**ANSWER, "evidence": []}, fetch("papers", "a"), fetch("table", "b")))
    setup.table.reads = 9
    assert len(setup.go(Model(REFUSE), first.run_id).steps) == 3 and setup.papers.reads == 1


def test_a_call_that_was_not_made_is_not_counted(setup):
    old = setup.store.open(None, ASKED)
    new = setup.store.open(old.run_id, ASKED)
    with pytest.raises(Stop):
        old.spend(.1, 1.0)
    old.spend(0.0, 1.0, settle=True)
    assert new.spend(.02, 1.0) == pytest.approx(.02)


def test_a_resumed_run_still_knows_what_it_had_and_what_failed(setup):
    offered = []

    class Noting(Model):
        def next(self, system, transcript, schema):
            fields = schema["properties"]
            offered.append((fields["action"]["enum"][0], fields["fetches"]["items"]["properties"]["source"]["enum"]))
            return super().next(system, transcript, schema)

    def broken(caller, text, allow):
        raise SourceError("no")

    setup.table.fetch = broken
    first = setup.go(Model(fetch("papers", "a"), fetch("papers", "a"), fetch("papers", "a")))
    setup.go(Noting(ANSWER), first.run_id)
    first = setup.go(Model(*[fetch("table", str(n)) for n in range(3)]))
    setup.go(Noting(fetch("papers", "a"), ANSWER), first.run_id)
    assert offered == [("answer", ["papers", "table"]), ("fetch", ["papers"]), ("fetch", ["papers", "table"])]
    assert setup.papers.reads == 2


def test_an_older_total_never_replaces_a_newer_one():
    written = []

    class Uneven:
        def execute(self, query, args=None):
            if query.startswith("insert into culver.attempts"):
                time.sleep(.002 * (len(written) % 3))
                written.append(args[1])
            return type("Rows", (), {"rowcount": 1, "fetchone": lambda self: (written[-1],)})()

    attempt = Attempt(Uneven(), "r", 1)
    threads = [threading.Thread(target=attempt.spend, args=(.01 * (n % 2), 1.0)) for n in range(40)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert written == sorted(written) and written[-1] == pytest.approx(.2)


# --- a store that fails ---

def cut(store):
    with psycopg.connect(store.db.dsn, autocommit=True) as c:
        c.execute("select pg_terminate_backend(%s)", [store.db.connection.info.backend_pid])


def test_a_dropped_connection_is_made_again(setup):
    cut(setup.store)
    r = setup.go(Model(fetch("papers", "bands"), ANSWER))
    assert r.status == "answered" and r.run_id and setup.steps(r.run_id) == 1


def test_a_connection_that_drops_during_a_run_changes_nothing(setup):
    class Cutting(Model):
        def next(self, *a):
            cut(setup.store)
            return super().next(*a)

    r = setup.go(Cutting(fetch("papers", "bands"), ANSWER, cost=.01))
    assert r.status == "answered" and r.run_id and setup.steps(r.run_id) == 1 and r.cost_usd == pytest.approx(.02)


def test_an_answer_is_given_even_if_the_store_is_gone(setup):
    class Losing(Model):
        def next(self, *a):
            if len(self.read) == 1:
                cut(setup.store)
                setup.store.db.dsn = "host=127.0.0.1 port=1"
            return super().next(*a)

    r = setup.go(Losing(fetch("papers", "bands"), ANSWER, cost=.01))
    assert (r.status, r.output, r.run_id) == ("answered", "done", None) and r.cost_usd == pytest.approx(.02)
    r = setup.go(Model(fetch("papers", "bands"), ANSWER))
    assert (r.status, r.run_id) == ("answered", None)
    with pytest.raises(psycopg.OperationalError):  # but without the store nobody knows whose run this is
        setup.go(Model(ANSWER), "some run")


@pytest.mark.parametrize("odd", ["\0", "half an emoji \ud83d", "\\u0000", "fine \U0001f600"])
def test_odd_characters_break_nothing(setup, odd):
    req = Request(Caller("ana", {"note": odd}), odd)
    first = setup.go(Model(fetch("papers", odd)), req=req)
    assert first.run_id and setup.steps(first.run_id) == 1
    r = setup.go(Model({**ANSWER, "output": odd}), first.run_id, req=req)
    assert (r.status, r.output, r.run_id) == ("answered", odd, first.run_id)


class Finds(Papers):
    """Papers that are found before the model is asked."""
    broken = False

    def first_look(self, caller, question, allow):
        return ["bands", "canteen"]

    def fetch(self, caller, text, allow):
        if self.broken and text == "canteen":
            raise SourceError("not now")
        return super().fetch(caller, text, allow)


def test_what_was_found_ahead_is_kept_and_what_is_missing_is_made_up_for(setup):
    setup.papers = Finds()
    setup.papers.broken = True
    first = setup.go(Model())
    assert first.status == "model_error" and [s["input"] for s in first.steps] == ["bands"]
    setup.papers.broken = False
    r = setup.go(Model(ANSWER), first.run_id)
    assert r.status == "answered" and [s["input"] for s in r.steps] == ["bands", "canteen"] and setup.steps(first.run_id) == 2


def test_what_was_found_ahead_is_dropped_when_access_is_lost(setup):
    setup.papers = Finds()
    first = setup.go(Model(fetch("table", "salaries")), permissions=grants("canteen", "bands"))
    model = Model(REFUSE)
    r = setup.go(model, first.run_id, grants("canteen"))
    assert "content of bands" not in model.read[0] and "rows of salaries" not in model.read[0] and "content of canteen" in model.read[0]
    assert [s["input"] for s in r.steps] == ["canteen"]
