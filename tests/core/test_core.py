import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backbone.core import Caller, Core, Item, Limits, Request, SourceError, today
from backbone.models import Scripted
from backbone.permissions import Everyone, RuleFile

TOTAL = {"type": "object", "properties": {"total": {"type": "number"}}, "required": ["total"]}
FETCH = {"action": "fetch", "source": "facts", "input": "x"}


class Facts:
    name = "facts"

    def describe(self, caller, allow):
        return "facts"

    def fetch(self, caller, text, allow):
        if text == "bad":
            raise SourceError("no")
        return [Item("facts: x", "four")]


def run(script, schema=TOTAL, permissions=None, rules=(), checks=(), **limits):
    core = Core(Scripted(script), [Facts()], permissions or Everyone(), rules)
    return core.handle(Request(Caller("ana", {"region": "north"}), "q", schema, Limits(**limits), checks))


def test_answer_carries_its_evidence():
    r = run([FETCH, {"action": "answer", "output": {"total": 4}, "evidence": ["e1"]}])
    assert (r.status, r.output) == ("answered", {"total": 4})
    assert r.evidence[0]["ref"] == "facts: x" and r.evidence[0]["digest"]


@pytest.mark.parametrize("cited", [[], None, ["e9"], "e1", [1]])
def test_no_evidence_means_no_answer(cited):
    r = run([FETCH, {"action": "answer", "output": {"total": 4}, "evidence": cited}])
    assert r.status == "unsupported" and r.output is None


@pytest.mark.parametrize("output", ["four", {"total": "4"}, {}, None, {"total": float("nan")}])
def test_wrong_form_is_never_delivered(output):
    r = run([FETCH, {"action": "answer", "output": output, "evidence": ["e1"]}])
    assert r.status == "invalid" and r.output is None


def test_a_bad_answer_can_be_corrected():
    bad = {"action": "answer", "output": {}, "evidence": ["e1"]}
    assert run([FETCH, bad, {**bad, "output": {"total": 4}}]).status == "answered"


def test_a_request_can_bring_its_own_checks():
    def even(output):
        return "the total must be even" if output["total"] % 2 else None

    odd = {"action": "answer", "output": {"total": 3}, "evidence": ["e1"]}
    assert run([FETCH, odd], checks=(even,)).status == "invalid"
    assert run([FETCH, odd, {**odd, "output": {"total": 4}}], checks=(even,)).output == {"total": 4}


def test_a_source_the_caller_may_not_use_is_hidden_and_refused():
    seen = []

    def script(calls, system, transcript):
        seen.append(system + transcript)
        return FETCH if calls == 1 else {"action": "refuse", "reason": "no access"}

    r = run(script, permissions=RuleFile([]))
    assert r.status == "refused" and "## facts" not in seen[0] and "four" not in seen[1]


def test_rules_and_caller_reach_the_model():
    def script(calls, system, transcript):
        ok = "Round up" in system and "region: north" in transcript and f"TODAY is {today()}" in transcript
        return {"action": "answer", "output": {"total": 1 if ok else 0}, "evidence": ["r1"]}

    assert run(script, rules=["Round up."]).output == {"total": 1}


def test_limits_hold():
    r = run([FETCH], steps=3)
    assert (r.status, len(r.steps), r.model_calls) == ("limit", 3, 4)

    class Slow:
        def next(self, *a):
            time.sleep(5)

    start = time.monotonic()
    r = Core(Slow(), [Facts()], Everyone()).handle(Request(Caller("a"), "q", limits=Limits(seconds=0.2)))
    assert r.status == "limit" and time.monotonic() - start < 1


def test_a_failing_model_is_reported_without_details():
    def script(*a):
        raise RuntimeError("POST http://10.0.0.7:8000/internal failed")

    r = run(script)
    assert r.status == "model_error" and r.reason and "10.0.0.7" not in str(r)


def test_a_form_never_makes_the_server_fetch_an_address():
    visits = []

    class Internal(BaseHTTPRequestHandler):
        def do_GET(self):
            visits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Internal)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    form = {"$ref": f"http://127.0.0.1:{server.server_port}/internal"}
    r = run([FETCH, {"action": "answer", "output": "x", "evidence": ["e1"]}], schema=form)
    server.shutdown()
    assert (r.status, visits) == ("invalid", [])


def test_a_form_may_refer_to_itself():
    form = {"$defs": {"n": {"type": "number"}}, "type": "object", "properties": {"total": {"$ref": "#/$defs/n"}}}
    assert run([FETCH, {"action": "answer", "output": {"total": 4}, "evidence": ["e1"]}], schema=form).status == "answered"


def test_the_asker_is_not_part_of_the_public_result():
    assert "caller" not in run([{"action": "refuse"}]).public()


class Paid(Facts):
    def fetch(self, caller, text, allow):
        return [Item("facts: x", "four", cost=0.04)]


class Broken(Facts):
    def fetch(self, caller, text, allow):
        raise RuntimeError("password=hunter2 rejected by db.internal")


def test_what_a_source_costs_counts_towards_the_limit():
    r = Core(Scripted([FETCH | {"input": str(i)} for i in range(9)]), [Paid()], Everyone()).handle(Request(Caller("a"), "q", limits=Limits(cost_usd=0.1)))
    assert r.status == "limit" and r.cost_usd == pytest.approx(0.08)


def test_a_source_that_breaks_is_a_problem_not_a_crash():
    seen = []

    def script(calls, system, transcript):
        seen.append(transcript)
        return FETCH if calls == 1 else {"action": "refuse", "reason": "the source failed"}

    r = Core(Scripted(script), [Broken()], Everyone()).handle(Request(Caller("a"), "q"))
    assert r.status == "refused" and "this source failed" in seen[1] and "hunter2" not in seen[1]


def test_a_rule_can_be_the_evidence_and_its_text_is_handed_out():
    r = run([{"action": "answer", "output": {"total": 5}, "evidence": ["r1"]}], rules=["VIP customers get 5 percent."])
    assert r.status == "answered" and r.evidence[0]["ref"] == "rule" and r.evidence[0]["text"] == "VIP customers get 5 percent."


def shown_to_the_model(item, max_chars):
    seen = []

    class Long(Facts):
        def fetch(self, caller, text, allow):
            return [item]

    def script(calls, system, transcript):
        seen.append(transcript)
        return FETCH if calls == 1 else {"action": "refuse"}

    Core(Scripted(script), [Long()], Everyone(), max_chars=max_chars).handle(Request(Caller("a"), "q"))
    return seen[1]


def test_a_long_result_ends_at_a_whole_line_and_says_what_is_missing():
    text = shown_to_the_model(Item("facts: x", "\n".join(f"row {i:03}" for i in range(200))), 100)
    assert "row 011\n(NOT COMPLETE: only the first 12 of 200 lines" in text and "row 012" not in text


def test_one_very_long_line_says_what_is_missing():
    assert "xxx\n(NOT COMPLETE: only the first 100 of 500 characters" in shown_to_the_model(Item("facts: x", "x" * 500), 100)


def test_the_model_is_told_when_the_source_left_something_out():
    assert "NOT COMPLETE" in shown_to_the_model(Item("facts: x", "row 1", cut=True), 100)
    assert "NOT COMPLETE" not in shown_to_the_model(Item("facts: x", "row 1"), 100)


class Slow(Facts):
    """Each look takes a moment, and notes how many looks were under way at the same time."""
    now = peak = 0

    def fetch(self, caller, text, allow):
        with LOCK:
            Slow.now += 1
            Slow.peak = max(Slow.peak, Slow.now)
        time.sleep(.1 if text == "slow" else .05)
        with LOCK:
            Slow.now -= 1
        return super().fetch(caller, text, allow) if text == "bad" else [Item(f"facts: {text}", f"about {text}")]


LOCK = threading.Lock()


def several(*texts):
    return {"action": "fetch", "fetches": [{"source": "facts", "input": t} for t in texts]}


def test_several_fetches_in_one_turn_run_side_by_side_and_keep_their_order():
    seen = []
    script = Scripted(lambda calls, system, transcript: seen.append(transcript) or (
        several("slow", "b", "bad") if calls == 1 else {"action": "answer", "output": "x", "evidence": ["e1", "e2"]}))
    r = Core(script, [Slow()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert Slow.peak == 3 and [e["ref"] for e in r.evidence] == ["facts: slow", "facts: b"]
    assert "[e1] facts: slow" in seen[1] and "[e2] facts: b" in seen[1] and "PROBLEM: no" in seen[1]
    assert len(r.steps) == 3 and r.model_calls == 2


def test_fetches_side_by_side_count_as_steps():
    r = run([several(*"abc"), several(*"defgh"), several("i")], steps=5)
    assert r.status == "limit" and len(r.steps) == 5


@pytest.mark.parametrize("fetches", [[], None, "x", [None], [{"source": 1}], {"source": "facts"}])
def test_a_list_of_fetches_that_makes_no_sense_is_a_problem_not_a_crash(fetches):
    r = run([{"action": "fetch", "fetches": fetches}, {"action": "refuse", "reason": "no"}])
    assert r.status == "refused" and ("no source called" if fetches else "not a complete") in r.steps[0]["problem"]


def run_final(rows, cut=False, fetches=("x",), **options):
    """The model says that the row it asks for is the answer. If it is not handed out, the model is asked again."""
    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", str(rows), rows=rows, cut=cut)]

    core = Core(Scripted([{**several(*fetches), "final": True}, {"action": "refuse", "reason": "looked"}]), [Rows()], Everyone())
    return core.handle(Request(Caller("ana"), "q", TOTAL, **options))


def test_a_row_that_is_the_answer_is_handed_out_without_another_call():
    r = run_final([{"total": 4}])
    assert (r.status, r.output, r.model_calls) == ("answered", {"total": 4}, 1)
    assert [e["ref"] for e in r.evidence] == ["facts: x"] and len(r.steps) == 1


@pytest.mark.parametrize("rows, options", [
    ([{"total": 0}], {}), ([{"total": None}], {}), ([], {}), (None, {}), ([{"total": 4}, {"total": 5}], {}), ([{"total": "4"}], {}),
    ([{"sum": 4}], {}), ([{"total": 4}], {"cut": True}), ([{"total": 4}], {"fetches": ("x", "y")}),
    ([{"total": 4}], {"checks": (lambda output: "too small",)}),
])
def test_with_any_doubt_the_model_looks_at_the_row_first(rows, options):
    r = run_final(rows, **options)
    assert (r.status, r.reason, r.model_calls) == ("refused", "looked", 2)


def test_asking_again_for_the_same_thing_leads_to_an_answer():
    schemas, transcripts, fetched = [], [], []

    class Watched(Facts):
        def fetch(self, caller, text, allow):
            fetched.append(text)
            return super().fetch(caller, text, allow) if text != "none" else []

    class Forgetful:
        def next(self, system, transcript, schema):
            schemas.append(schema["properties"]["action"]["enum"])
            transcripts.append(transcript)
            script = [several("x", "none"), several("x"), {"action": "nonsense"}, several("none"), several("x", "y")]
            return script[len(schemas) - 1] if len(schemas) <= 5 else {"action": "answer", "output": "four", "evidence": ["e1"]}, 0

    r = Core(Forgetful(), [Watched()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert r.status == "answered" and sorted(fetched) == ["none", "x", "x", "y"]  # something new came along the last time
    assert ["fetch" in s for s in schemas] == [True, True, False, True, False, True]
    assert "You already have this: e1." in transcripts[2] and "nothing was found for 'none'" in transcripts[4]


def test_a_source_that_keeps_failing_takes_a_break():
    offered = []

    class Other(Facts):
        name = "other"

    class Stubborn:
        def next(self, system, transcript, schema):
            offered.append(schema["properties"]["fetches"]["items"]["properties"]["source"]["enum"])
            script = [several("bad")] * 3 + [{"action": "fetch", "fetches": [{"source": "other", "input": "x"}]}]
            return script[len(offered) - 1] if len(offered) <= 4 else {"action": "answer", "output": "x", "evidence": ["e1"]}, 0

    r = Core(Stubborn(), [Facts(), Other()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert r.status == "answered" and offered == [["facts", "other"]] * 3 + [["other"], ["facts", "other"]]
    offered.clear()
    Core(Stubborn(), [Facts()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert set(map(tuple, offered)) == {("facts",)}  # the only source is always offered


def test_a_fetch_that_names_nothing_is_read_as_the_answer_it_came_with():
    assert run([FETCH, {"action": "fetch", "output": {"total": 4}, "evidence": ["e1"]}]).output == {"total": 4}
    assert run([FETCH, {"action": "fetch", "output": {"total": 4}, "evidence": ["e9"]}]).status == "unsupported"  # judged like any other
    r = run([{"action": "fetch"}, {"action": "fetch", "fetches": []}, FETCH, {"action": "refuse", "reason": "no"}])
    assert r.status == "refused" and "not a complete" in r.steps[0]["problem"]


def test_the_last_turn_can_still_make_an_answer_of_what_was_found():
    r = run([FETCH, {"action": "answer", "output": {"total": 4}, "evidence": ["e1"]}], steps=1)
    assert r.output == {"total": 4} and len(r.steps) == 1
    assert run([FETCH, {"action": "answer", "output": {}, "evidence": ["e1"]}], steps=1).status == "invalid"  # no turn left to correct it
