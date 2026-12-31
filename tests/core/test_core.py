import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from culver.budget import Budget, Stop
from culver.core import Caller, Core, Item, Limits, Request, SourceError, as_form, tells, today
from culver.models import Scripted
from culver.permissions import Everyone, RuleFile
from culver.prompt import EMPTY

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


def test_rule_ids_are_named_only_if_there_are_rules():
    """Or a model takes "r4" for rule 4 of a document, and the answer has to be sent back."""
    seen = []
    model = SimpleNamespace(next=lambda system, *_: seen.append(system) or ({"action": "refuse", "reason": "no"}, 0.0))
    for rules in ([], ["Be kind."]):
        Core(model, [Facts()], Everyone(), rules).handle(Request(Caller("ana"), "q"))
    assert ['"r1"' in s for s in seen] == [False, True]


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


def test_several_fetches_in_one_turn_run_side_by_side():
    seen = []
    script = Scripted(lambda calls, system, transcript: seen.append(transcript) or (
        several("slow", "b", "bad") if calls == 1 else {"action": "answer", "output": "x", "evidence": ["e1", "e2"]}))
    r = Core(script, [Slow()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert Slow.peak == 3 and [e["ref"] for e in r.evidence] == ["facts: b", "facts: slow"]  # as they came in
    assert "[e1] facts: b" in seen[1] and "[e2] facts: slow" in seen[1] and "PROBLEM: no" in seen[1]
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
    ([{"sum": 4, "more": 1}], {}), ([{"total": 4}], {"cut": True}), ([{"total": 4}], {"fetches": ("x", "y")}),
    ([{"total": 4}], {"checks": (lambda output: "too small",)}),
])
def test_with_any_doubt_the_model_looks_at_the_row_first(rows, options):
    r = run_final(rows, **options)
    assert (r.status, r.reason, r.model_calls) == ("refused", "looked", 2)


@pytest.mark.parametrize("rows", [[{"total": 4, "more": 1}], [{"sum": 4}]])
def test_only_what_was_asked_for_is_handed_out(rows):
    r = run_final(rows)
    assert (r.status, r.output, r.model_calls) == ("answered", {"total": 4}, 1)


def a_list(of, name="found"):
    return {"type": "object", "properties": {name: {"type": "array", "items": of}}, "required": [name], "additionalProperties": False}


PAIR = {"type": "object", "properties": {"sku": {"type": "string"}, "pieces": {"type": "integer"}}, "required": ["sku", "pieces"], "additionalProperties": False}
TEXT = {"type": "string"}


@pytest.mark.parametrize("form, rows, output", [
    (a_list(TEXT), [{"name": "a"}, {"name": "b"}], {"found": ["a", "b"]}),
    (a_list(TEXT), [{"found": "a", "id": 1}, {"found": "b", "id": 2}], {"found": ["a", "b"]}),
    (a_list(PAIR), [{"pieces": 4, "sku": "a", "id": 1}], {"found": [{"sku": "a", "pieces": 4}]}),
    ({"type": "array", "items": PAIR}, [{"sku": "a", "pieces": 4}, {"sku": "b", "pieces": 5}], [{"sku": "a", "pieces": 4}, {"sku": "b", "pieces": 5}]),
    (a_list(TEXT), [{"name": "a"}, {"name": "a"}], None),  # is it meant to stand there twice?
    (a_list(TEXT), [{"name": "a", "id": 1}], None),  # which column is meant?
    (a_list(PAIR), [{"sku": "a"}], None),
    (a_list(PAIR), [{"sku": "a", "pieces": 4, "id": 1}, {"sku": "a", "pieces": 4, "id": 2}], None),  # the same twice, once the id is gone
    (a_list(TEXT), [{"found": ["a", "b"]}], {"found": ["a", "b"]}),  # the list is there already
    (a_list({}), [{"found": ["a", "b"]}], {"found": ["a", "b"]}),
    (a_list({}), [{"a": 1}, {"a": 3}], None),  # nobody said what the list should hold
    ({"type": "array", "items": True}, [{"a": 1}], None),
    ({"type": "array", "items": [TEXT]}, [{"a": 1}], None),
    ({"type": "object", "properties": {"total": True}}, [{"total": 4}], {"total": 4}),
    ({"type": ["object", "null"], "properties": {"total": {"type": ["integer", "null"]}}}, [{"total": 4}], {"total": 4}),
    ({}, [{"total": 4}], None),
    (True, [{"total": 4}], None),
    (None, [{"total": 4}], None),
    (TEXT, [{"name": "a"}], None),
])
def test_rows_are_put_into_the_form(form, rows, output):
    assert as_form(rows, form) == output


def test_what_a_final_fetch_rests_on_is_named_as_well():
    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", "", rows=[{"total": 4}])]

    script = Scripted([{**several("x"), "final": True, "evidence": ["r1", "e1", "e9", 3]}])
    r = Core(script, [Rows()], Everyone(), ["Count in pairs."]).handle(Request(Caller("ana"), "q", TOTAL))
    assert [e["ref"] for e in r.evidence] == ["facts: x", "rule"]


def test_the_model_is_told_why_nothing_was_handed_out():
    seen = []

    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", "0", rows=[{"total": 0}])]

    def script(calls, system, transcript):
        seen.append(transcript)
        return {**several("x"), "final": True} if calls == 1 else {"action": "answer", "output": {"total": 0}, "evidence": ["e1"]}

    r = Core(Scripted(script), [Rows()], Everyone()).handle(Request(Caller("ana"), "q", TOTAL))
    assert r.output == {"total": 0} and r.model_calls == 2 and EMPTY in seen[1]


def test_a_long_list_handed_back_does_not_use_up_the_check_for_slips():
    rows = [{"sku": f"PMP-{n:04}-{'x' * 40}", "pieces": n} for n in range(1, 201)]

    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", "\n".join(map(str, rows)), rows=rows)]

    r = Core(Scripted([{**several("x"), "final": True}]), [Rows()], Everyone()).handle(Request(Caller("ana"), "q", a_list(PAIR)))
    assert r.status == "answered" and r.output == {"found": rows} and r.model_calls == 1


@pytest.mark.parametrize("rows, output", [([{"found": "Oak Farm", "spent": 0}], "nobody"), ([{"found": "Oak Farm", "spent": None}], "nobody"),
                                          ([{"found": "Oak Farm", "spent": 9}], ["Oak Farm"])])
def test_the_first_of_those_who_bought_nothing_did_not_buy_the_most(rows, output):
    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", str(rows), rows=rows)]

    looks = []

    def script(calls, system, transcript):
        looks.append(transcript)
        return {**several("x"), "final": True} if calls == 1 else {"action": "answer", "output": {"found": ["nobody"]}, "evidence": ["e1"]}

    r = Core(Scripted(script), [Rows()], Everyone()).handle(Request(Caller("ana"), "who bought the most?", a_list(TEXT)))
    assert r.output == {"found": [output] if output == "nobody" else output} and EMPTY not in looks[-1]


RULES = ["Write N for north, S for south.", "Customers whose name starts with 'TEST' are not real, and that's that."]


class Same(Facts):
    """Finds the same rows whatever it is asked."""
    def __init__(self, *found):
        self.found = found

    def fetch(self, caller, text, allow):
        return [Item(f"facts: {text}", str(self.found), rows=[{"found": f} for f in self.found])]


@pytest.mark.parametrize("found, calls", [("north", 2), ("TEST account 14", 2), ("Testing Ltd", 2), ("North West", 1), ("east", 1), ("northern", 1), ("", 2)])
def test_a_value_that_a_rule_names_is_looked_at_first(found, calls):
    script = Scripted([{**several("x"), "final": True}, {"action": "answer", "output": {"found": ["seen"]}, "evidence": ["e1"]}])
    r = Core(script, [Same(found)], Everyone(), RULES).handle(Request(Caller("ana"), "where?", a_list(TEXT)))
    assert r.model_calls == calls and r.output == {"found": ["seen" if calls == 2 else found]}


def test_a_value_that_a_rule_names_is_held_back_only_once():
    """The right value can be named in the rule as well, and a long list is not shown in full, so the model must be able to insist."""
    found, final = [f"{n} N" for n in range(1, 180)] + ["N"], {"final": True}
    for again in ("x", "x in other words"):
        r = Core(Scripted([{**several("x"), **final}, {**several(again), **final}]), [Same(*found)], Everyone(), RULES).handle(
            Request(Caller("ana"), "which?", a_list(TEXT)))
        assert (r.status, r.model_calls, r.output) == ("answered", 2, {"found": found}), again
        assert len(r.steps) == (1 if again == "x" else 2) and r.evidence[0]["ref"] == f"facts: {again}"


def test_insisting_on_something_else_is_no_answer():
    script = Scripted([{**several("x"), "final": True}, several("x"), {**several("x", "y"), "final": True}, {"action": "refuse", "reason": "over"}])
    r = Core(script, [Same("north")], Everyone(), RULES).handle(Request(Caller("ana"), "where?", a_list(TEXT)))
    assert (r.status, r.model_calls) == ("refused", 4)


class Ahead(Facts):
    """A source that knows by itself what a request needs."""
    asked = ()

    def first_look(self, caller, question, allow):
        self.asked = (*self.asked, question)
        if question == "broken":
            raise RuntimeError("no")
        return ["one", "two"] if allow("read", {"type": "thing", "id": "a"}) else []

    def fetch(self, caller, text, allow):
        if text == "two":
            raise SourceError("not here")
        return [Item(f"facts: {text}" + "!" * 200, f"content of {text}", rows=[] if text == "nothing" else None)]


def ask_ahead(question="q", permissions=None, source=None, **options):
    seen = []

    def script(calls, system, transcript):
        seen.append(transcript)
        known = "e1" if "[e1]" in transcript else "r1"
        return {"action": "answer", "output": "yes", "evidence": [known]}

    return Core(Scripted(script), [source or Ahead()], permissions or Everyone(), ["rule"]).handle(Request(Caller("ana"), question, **options)), seen[0]


def test_what_a_source_finds_by_itself_is_there_before_the_model_is_asked():
    r, transcript = ask_ahead()
    assert "FOUND FOR YOU in facts" in transcript and "content of one" in transcript and "not here" not in transcript
    assert r.model_calls == 1 and len(r.evidence) == 1 and len(r.evidence[0]["ref"]) < 110


@pytest.mark.parametrize("limit, taken", [(1, ["a"]), (2, ["one", "a"]), (3, ["one", "a", "b"])])
def test_looking_ahead_counts_and_leaves_the_model_half_of_the_steps(limit, taken):
    script = Scripted([several("a", "b", "c"), {"action": "refuse", "reason": "no"}])
    r = Core(script, [Ahead()], Everyone()).handle(Request(Caller("ana"), "q", limits=Limits(steps=limit)))
    assert (r.status, r.reason) == ("refused", "no") and [s["input"] for s in r.steps] == taken


def test_looking_ahead_is_only_a_help():
    r, transcript = ask_ahead("broken")
    assert r.status == "answered" and "FOUND FOR YOU" not in transcript


class SlowAhead(Ahead):
    """Finds one thing at once, and nothing after that."""
    def fetch(self, caller, text, allow):
        if text == "two":
            time.sleep(3)
        return super().fetch(caller, text, allow)


class Hangs(Ahead):
    def first_look(self, caller, question, allow):
        time.sleep(3)


@pytest.mark.parametrize("source, found", [(SlowAhead(), True), (Hangs(), False)])
def test_nobody_waits_long_for_looking_ahead(source, found):
    began = time.monotonic()
    r, transcript = ask_ahead(source=source)
    assert r.status == "answered" and time.monotonic() - began < 1.5 and ("content of one" in transcript) is found


@pytest.mark.parametrize("how_many, looks", [(1, 2), (3, 6), (6, 6), (9, 6)])
def test_many_sources_still_look_ahead(how_many, looks):
    class Finds(Facts):
        def first_look(self, caller, question, allow):
            return ["one", "two"]

    sources = [Finds() for _ in range(how_many)]
    for n, source in enumerate(sources):
        source.name = f"facts{n}"
    r = Core(Scripted([{"action": "refuse", "reason": "no"}]), sources, Everyone()).handle(Request(Caller("ana"), "q"))
    assert len(r.steps) == looks


def test_the_sources_share_the_steps_for_looking_ahead():
    other = Ahead()
    other.name = "others"
    r = Core(Scripted([{"action": "refuse", "reason": "no"}]), [Ahead(), other], Everyone()).handle(Request(Caller("ana"), "q", limits=Limits(steps=4)))
    assert [(s["source"], s["input"]) for s in r.steps] == [("facts", "one"), ("others", "one")]


def test_looking_ahead_asks_for_permission():
    class Some:
        def allowed(self, caller, action, resource):
            return resource["type"] == "source"

    assert "FOUND FOR YOU" not in ask_ahead(permissions=Some())[1]

    class Nobody:
        def allowed(self, caller, action, resource):
            return False

    source = Ahead()
    assert "FOUND FOR YOU" not in ask_ahead(permissions=Nobody(), source=source)[1] and source.asked == ()


def test_in_a_conversation_the_question_before_counts_too():
    source = Ahead()
    ask_ahead("and in May?", source=source, earlier=(("old", "x"), ("sales in April?", "5")))
    assert source.asked == ("sales in April?\nand in May?",)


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
            script = [several("x", "none"), several("x"), several("none"), {"action": "nonsense"}, several("x", "y", "y")]
            return script[len(schemas) - 1] if len(schemas) <= 5 else {"action": "answer", "output": "four", "evidence": ["e1"]}, 0

    r = Core(Forgetful(), [Watched()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert r.status == "answered" and sorted(fetched) == ["none", "x", "y"]  # nothing is done twice
    assert ["fetch" in s for s in schemas] == [True, True, True, False, True, True]  # the second time in a row was enough
    assert "You already have this: e1." in transcripts[2] and "nothing was found for 'none'" in transcripts[3]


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


def test_a_fetch_that_names_nothing_is_never_an_answer():
    r = run([FETCH, {"action": "fetch", "output": {"total": 4}, "evidence": ["e1"]}, {"action": "refuse", "reason": "no"}])
    assert r.status == "refused" and "not a complete" in r.steps[1]["problem"]


def test_the_last_turn_can_still_make_an_answer_of_what_was_found():
    r = run([FETCH, {"action": "answer", "output": {"total": 4}, "evidence": ["e1"]}], steps=1)
    assert r.output == {"total": 4} and len(r.steps) == 1
    assert run([FETCH, {"action": "answer", "output": {}, "evidence": ["e1"]}], steps=1).status == "invalid"  # no turn left to correct it


@pytest.mark.parametrize("value, says_something", [
    (4, True), ("x", True), ("0815-A", True), ("10 euros", True), ({"a": {"b": 1}}, True), (["x"], True),
    ("SKU 0815", True), ("EUR 0.00", False), ("0 of 12", False), ("0:00:00", False), (0, False), (0.0, False), (None, False), (False, False), ("", False), ("  ", False), ("0", False), ("0.00 euros", False), ("-0", False),
    ([], False), ([None], False), ({"north": {"orders": 0}}, False), ({"a": 1, "b": "0,00"}, False),
])
def test_what_counts_as_doubt(value, says_something):
    assert tells(value) == says_something


def test_a_row_is_not_handed_out_if_the_form_does_not_name_its_fields():
    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item("facts: x", "", rows=[{"sum": 4, "region": "south"}])]

    script = [{**FETCH, "final": True}, {"action": "refuse", "reason": "looked"}]
    for form in ({"type": "object"}, {"type": "object", "properties": {"total": {"type": "number"}}}):
        assert Core(Scripted(script), [Rows()], Everyone()).handle(Request(Caller("ana"), "q", form)).reason == "looked"


def test_a_list_cut_off_at_the_step_limit_is_not_the_whole_answer():
    seen = []

    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", "", rows=[{"total": 4}])]

    def script(calls, system, transcript):
        seen.append(transcript)
        return [several("a"), {**several("b", "c"), "final": True}, {"action": "refuse", "reason": "half"}][calls - 1]

    r = Core(Scripted(script), [Rows()], Everyone()).handle(Request(Caller("ana"), "q", TOTAL, Limits(steps=2)))
    assert r.reason == "half" and "1 more fetches of that turn were not done" in seen[2]


def test_what_is_finished_is_kept_while_a_neighbour_still_works():
    kept, release = [], threading.Event()

    class Notes:
        run_id, spent, seconds, steps = "r", 0.0, 0.0, ()

        def open(self, run_id, req): return self
        def spend(self, *a, **k): return None
        def close(self, result): pass
        def add(self, n, step, seconds): kept.append(step["input"])

    class Uneven(Facts):
        def fetch(self, caller, text, allow):
            if text == "slow":
                release.wait(5)
            return [Item(text, text)]

    core = Core(Scripted([several("slow", "a", "b"), {"action": "answer", "output": "x", "evidence": ["e3"]}]), [Uneven()], Everyone(), store=Notes())
    results = []
    thread = threading.Thread(target=lambda: results.append(core.handle(Request(Caller("ana"), "q"))))
    thread.start()
    for _ in range(100):
        if len(kept) == 2:
            break
        time.sleep(.01)
    assert sorted(kept) == ["a", "b"]
    release.set()
    thread.join()
    assert results[0].evidence[0]["ref"] == "slow"


def test_what_the_others_found_is_kept_when_one_ends_the_run():
    class Dear(Facts):
        def most(self, caller, text): return .09 if text == "dear" else 0.0
        def fetch(self, caller, text, allow): return [Item(text, text, cost=.02 if text == "first" else 0.0)]

    r = Core(Scripted([several("first"), several("dear", "a", "b")]), [Dear()], Everyone()).handle(
        Request(Caller("ana"), "q", limits=Limits(cost_usd=.1)))
    assert r.status == "limit" and sorted(s["input"] for s in r.steps) == ["a", "b", "first"]


def test_a_call_waits_for_money_that_is_only_set_aside():
    class Careful(Facts):
        now = peak = 0

        def most(self, caller, text): return .06
        def fetch(self, caller, text, allow):
            time.sleep(.02)
            return [Item(text, text, cost=.01)]

    core = Core(Scripted([several("a", "b", "c", "d"), {"action": "answer", "output": "x", "evidence": ["e4"]}]), [Careful()], Everyone())
    r = core.handle(Request(Caller("ana"), "q", limits=Limits(cost_usd=.1)))
    assert r.status == "answered" and r.cost_usd == pytest.approx(.04)


def test_no_call_starts_after_the_time_is_up(monkeypatch):
    clock, started, first = [0], [], threading.Event()
    monkeypatch.setattr("culver.budget.time", SimpleNamespace(monotonic=lambda: clock[0]))  # so a busy machine changes nothing

    def slow_store(dollars, settle):
        if not settle:
            if clock[0]:
                first.wait(5)  # the first call is under way before the next one gets its turn
            clock[0] += 60

    def call():
        started.append(budget.left())
        first.set()
        return None, .001

    def pay():
        try:
            budget.pay("x", .001, call)
        except Stop:
            pass

    budget = Budget(Limits(seconds=100), slow_store)
    threads = [threading.Thread(target=pay) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert started == [40]  # the store uses up the time of the second call, and the others come too late


def test_one_bad_turn_does_not_send_a_source_on_a_break():
    offered = []

    class Other(Facts):
        name = "other"

    class Hasty:
        def next(self, system, transcript, schema):
            offered.append(schema["properties"]["fetches"]["items"]["properties"]["source"]["enum"])
            return (several("bad", "bad ", " bad") if len(offered) == 1 else {"action": "refuse", "reason": "no"}), 0

    class Strict(Facts):
        def fetch(self, caller, text, allow):
            raise SourceError("no")

    Core(Hasty(), [Strict(), Other()], Everyone()).handle(Request(Caller("ana"), "q"))
    assert offered[1] == ["facts", "other"]


@pytest.mark.parametrize("steps", [2.0, 2.5])
def test_a_limit_given_as_a_float_works(steps):
    r = run([{**FETCH, "input": str(n)} for n in range(9)], steps=steps)
    assert r.status == "limit" and len(r.steps) == 2 and r.model_calls == 3


def test_judging_a_long_text_takes_no_time():
    start = time.monotonic()
    tells("0" + "." * 100_000 + "1")
    run([FETCH, {"action": "answer", "output": ["9" * 100_000 + " ", *(f"NEW-{n}" for n in range(5000))], "evidence": ["e1"]}], schema=None)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("output, asked", [
    ("VLZ-2", True), ({"skus": ["VLV-2", "vlz-2"]}, True), ("VLV-2", False), ({"skus": ["vlv-2"]}, False), ("Q3", False),
    ("3 parts of VLV", False), ("2026-12-30", False), (12, False), ("plain", False), ("MÜL-7", True), ("2026-03-01T09:30:00Z", False),
    ("VLV2", False), ("36months", False), ([{"deep": [["x-17"]]}], True), ([f"NEW-{n}" for n in range(500)], True),
])
def test_a_code_that_was_read_nowhere_is_questioned_once(output, asked):
    class Codes(Facts):
        def fetch(self, caller, text, allow):
            return [Item("facts: x", "sku VLV-2, 36 months")]

    def core(*replies):
        return Core(Scripted([FETCH, *replies]), [Codes()], Everyone()).handle(Request(Caller("ana"), "q", {}))

    slip, right = ({"action": "answer", "output": o, "evidence": ["e1"]} for o in (output, "right"))
    assert core(slip, right).output == ("right" if asked else output)
    assert core(slip, slip).output == output  # it may have been put together on purpose


def test_a_doubt_about_a_code_never_costs_the_answer():
    slip = {"action": "answer", "output": "VLZ-2", "evidence": ["e1"]}
    for limits in ({"steps": 1}, {"corrections": 0}):
        assert run([FETCH, slip], schema=None, **limits).output == "VLZ-2"


def test_the_answer_stands_if_there_is_no_money_or_time_to_ask_again():
    class Model:
        def __init__(self, after): self.calls, self.after = 0, after
        def most(self, *a): return .02
        def next(self, system, transcript, schema, most):
            self.calls += 1
            if self.calls > 2: self.after()
            return FETCH if self.calls == 1 else {"action": "answer", "output": "VLZ-2", "evidence": ["e1"]}, .02

    def fails():
        raise RuntimeError("no reply")

    for limits, after in (({"cost_usd": .04}, None), ({"seconds": .2}, lambda: time.sleep(1)), ({}, fails)):
        r = Core(Model(after), [Facts()], Everyone()).handle(Request(Caller("ana"), "q", None, Limits(**limits)))
        assert (r.status, r.output, len(r.evidence)) == ("answered", "VLZ-2", 1)


def test_a_model_that_refuses_after_a_doubt_or_looks_again_is_taken_at_its_word():
    slip = {"action": "answer", "output": "VLZ-2", "evidence": ["e1"]}
    assert run([FETCH, slip, {"action": "refuse", "reason": "no"}], schema=None).status == "refused"
    assert run([FETCH, slip, {**FETCH, "input": "more"}, {"action": "nonsense"}], schema=None, corrections=1).status == "invalid"


def test_half_an_emoji_in_a_reply_does_not_reach_the_model():
    seen = []

    def script(calls, system, transcript):
        seen.append(transcript)
        return {"action": "answer", "output": "\ud83d" if calls == 1 else "x", "evidence": [] if calls == 1 else ["r1"]}

    assert run(script, schema=None, rules=["be kind"]).output == "x" and seen[1].encode()


@pytest.mark.parametrize("replies, model_calls", [
    (["region = 'north'", "all"], 3),  # told why, then done in a way that works for everybody
    (["region = 'north'"], 4),  # the answer is right, even if it can never be saved
    (["all"], 1),
])
def test_an_answer_that_cannot_be_repeated_is_sent_back_when_it_should_be(replies, model_calls):
    problems, asked = [], iter(replies)

    class Rows(Facts):
        def fetch(self, caller, text, allow):
            return [Item(f"facts: {text}", "4", rows=[{"total": 4}])]

    def script(calls, system, transcript):
        problems.append("describes the person who asked" in transcript)
        if (calls == 1 or problems == [False, False, True]) and (query := next(asked, None)):
            return {**several(query), "final": True}
        return {"action": "answer", "output": {"total": 4}, "evidence": ["e1"]}

    core = Core(Scripted(script), [Rows()], Everyone())
    r = core.handle(Request(Caller("ana", {"region": "north"}), "q", TOTAL, repeatable=True))
    assert (r.status, r.output, r.model_calls) == ("answered", {"total": 4}, model_calls)


# --- conversations ---

def heard(**request):
    """What the model is shown for a request."""
    seen = []

    def reply(calls, system, transcript):
        seen.append(transcript)
        return {"action": "refuse", "reason": "no"}

    Core(Scripted(reply), [], Everyone()).handle(Request(Caller("ana"), "And in May?", **request))
    return seen[0]


def test_a_single_question_is_told_nothing_about_conversations():
    assert "EARLIER" not in heard() and "chat" not in heard()


def test_a_conversation_is_retold_from_its_last_part():
    told = heard(earlier=tuple((f"question {n}", f"answer {n}") for n in range(9)))
    assert "question 8" in told and "answer 3" in told and "question 2" not in told
    assert told.index("answer 8") < told.index("REQUEST from ana") and "chat" in told
    assert "EARLIER" not in heard(earlier=()) and "chat" in heard(earlier=())  # its first message


def test_an_earlier_answer_is_no_evidence():
    core = Core(Scripted([{"action": "answer", "output": "12", "evidence": ["earlier"]}]), [], Everyone())
    assert core.handle(Request(Caller("ana"), "Again?", earlier=(("How many?", "12"),))).status == "unsupported"


def test_an_empty_answer_with_a_reason_is_a_refusal():
    core = Core(Scripted([{"action": "answer", "output": "", "reason": "I found nothing."}]), [], Everyone())
    r = core.handle(Request(Caller("ana"), "q"))
    assert (r.status, r.reason, r.model_calls) == ("refused", "I found nothing.", 1)


def test_a_watcher_that_fails_does_not_stop_the_run():
    def broken(step):
        raise RuntimeError("the window was closed")

    core = Core(Scripted([FETCH, {"action": "answer", "output": "x", "evidence": ["e1"]}]), [Facts()], Everyone())
    assert core.handle(Request(Caller("ana"), "q", notice=broken)).status == "answered"
