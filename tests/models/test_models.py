import inspect
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from jsonschema import Draft202012Validator

from backbone.budget import Stop
from backbone.core import Caller, Core, Limits, ModelError, Request
from backbone.models import Claude, OpenAICompatible, Scripted
from backbone.models._price import Price
from backbone.permissions import Everyone
from backbone.prompt import action_schema, one_form_per_action
from tests.contracts import contract, model_contract


@pytest.fixture
def chat_server():
    class H(BaseHTTPRequestHandler):
        text, usage, status, ended, seen = '{"action": "refuse"}', {"prompt_tokens": 1000, "completion_tokens": 100}, 200, "stop", []

        def do_POST(self):
            H.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"choices": [{"message": {"content": H.text}, "finish_reason": H.ended}], "usage": H.usage}).encode()
            self.send_response(H.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield H, f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@contract
def test_scripted():
    model_contract(Scripted([{"action": "refuse"}]))


@contract
def test_openai_compatible(chat_server):
    model_contract(OpenAICompatible(chat_server[1]))


def test_a_cut_off_reply_is_passed_on_not_guessed(chat_server):
    chat_server[0].text = '{"action": "ans'
    assert "unreadable" in OpenAICompatible(chat_server[1]).next("s", "t", {})[0]


def test_the_price_is_counted_from_what_the_server_reports(chat_server):
    model = OpenAICompatible(chat_server[1], price=(1.0, 5.0))
    assert model.next("s", "t", {})[1] == pytest.approx(.0015)
    chat_server[0].usage = None  # a server that does not say costs the most it can
    assert model.next("s", "t", {})[1] >= 700 * 5 / 1e6
    assert OpenAICompatible(chat_server[1]).next("s", "t", {})[1] == 0


def test_a_server_with_a_key_needs_a_price():
    with pytest.raises(ValueError, match="price"):
        OpenAICompatible("http://127.0.0.1:1", key="k")
    OpenAICompatible("http://127.0.0.1:1", key="k", price=(0, 0))


def test_a_reply_may_only_be_as_long_as_the_money_allows(chat_server):
    model = OpenAICompatible(chat_server[1], price=(1.0, 5.0), max_tokens=4000)
    most = model.most("s", "t", {})
    model.next("s", "t", {}, most)
    model.next("s", "t", {}, most - .01)
    assert [s["max_tokens"] for s in chat_server[0].seen[-2:]] == [4000, 2000]
    with pytest.raises(Stop, match="cost limit"):
        model.next("s", "t", {}, .002)


def test_a_call_that_may_cost_its_most_is_never_cut_short():
    """The sums are done with fractions that a computer rounds, so many sizes and prices are tried."""
    for size in range(300):
        for price in ((1.0, 5.0), (.1, .5), (.15, .6), (2.5, 10.0), (0, 3.0)):
            sums = Price(price, 700)
            assert sums.room(sums.most("s" * size, "t", {}), "s" * size, "t", {}) == 700


def test_a_hosted_model_never_passes_the_cost_limit(chat_server):
    chat_server[0].usage = {"prompt_tokens": 2000, "completion_tokens": 700}  # as dear as it gets, and never a usable reply
    chat_server[0].text = "no"
    model = OpenAICompatible(chat_server[1], price=(1.0, 5.0))
    result = Core(model, [], Everyone(), ["rule"]).handle(Request(Caller("a"), "q", limits=Limits(cost_usd=.05, steps=50, corrections=50)))
    assert result.status == "limit" and .02 < result.cost_usd <= .05


def test_errors_never_name_the_server(chat_server):
    chat_server[0].status = 500
    slow = OpenAICompatible(chat_server[1])
    slow.http = httpx.Client(transport=httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("http://127.0.0.1/x"))))
    for model, cost in ((OpenAICompatible(chat_server[1]), 0), (OpenAICompatible("http://127.0.0.1:1"), 0), (slow, None)):
        with pytest.raises(ModelError) as e:
            model.next("s", "t", {})
        assert "127.0.0.1" not in str(e.value) and e.value.cost == cost


def test_half_a_description_is_never_passed_on(chat_server, tmp_path):
    (tmp_path / "a.png").write_bytes(b"picture")
    chat_server[0].text, chat_server[0].ended = "22 pie", "length"
    with pytest.raises(ModelError, match="cut off"):
        OpenAICompatible(chat_server[1]).look(str(tmp_path / "a.png"), "how many?")


@pytest.mark.parametrize("model", [Claude, OpenAICompatible])
def test_every_adapter_for_a_paid_service_can_say_the_most_a_call_costs(model):
    assert "most" in inspect.signature(model.next).parameters and callable(model.most)


def test_a_server_of_your_own_gets_one_complete_form_for_each_action(chat_server):
    schema = action_schema({"$defs": {"n": {"type": "integer"}}, "type": "object", "properties": {"total": {"$ref": "#/$defs/n"}}}, ["facts"])
    OpenAICompatible(chat_server[1]).next("s", "t", schema)
    OpenAICompatible(chat_server[1], key="k", price=(1, 1)).next("s", "t", schema)
    own, hosted = (sent["response_format"]["json_schema"]["schema"] for sent in chat_server[0].seen)
    assert hosted == schema and "$defs" in own
    reply = Draft202012Validator(own).is_valid
    fetch = {"action": "fetch", "fetches": [{"source": "facts", "input": "x"}]}
    assert reply(fetch) and reply({**fetch, "final": True}) and reply({"action": "refuse", "reason": "no"})
    assert reply({"action": "answer", "output": {"total": 4}, "evidence": ["e1"]})
    for half in ({"action": "fetch"}, {"action": "fetch", "fetches": []}, {"action": "answer", "output": {"total": 4}}, {"action": "refuse"},
                 {"action": "answer", "output": {"total": "4"}, "evidence": ["e1"]}):
        assert not reply(half)
    schema = action_schema(None, may_fetch=False)
    assert [f["properties"]["action"]["enum"] for f in one_form_per_action(schema)["anyOf"]] == [["answer"], ["refuse"]]
