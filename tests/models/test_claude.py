"""The Claude adapter against a stand-in for the service, so no key and no money is needed."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import anthropic
import pytest

from culver.budget import Stop
from culver.core import Caller, Core, Limits, ModelError, Request, action_schema
from culver.models import Claude, claude
from culver.permissions import Everyone
from tests.contracts import contract, model_contract


@pytest.fixture
def service():
    class Service(BaseHTTPRequestHandler):
        text, stop, seen, errors, wait = '{"action": "refuse"}', "end_turn", [], [], 0

        def do_POST(self):
            Service.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            time.sleep(Service.wait)
            if Service.errors:
                self.send_response(Service.errors.pop(0))
                self.send_header("Content-Length", "0")
                return self.end_headers()
            body = json.dumps({
                "id": "msg_1", "type": "message", "role": "assistant", "model": "m", "stop_sequence": None,
                "content": [{"type": "text", "text": Service.text}], "stop_reason": Service.stop,
                "usage": {"input_tokens": 1_000_000, "output_tokens": 100_000}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = anthropic.Anthropic(api_key="test", base_url=f"http://127.0.0.1:{server.server_port}",
                                 http_client=anthropic.DefaultHttpxClient(trust_env=False))
    yield Service, Claude("some-model", price=(1.0, 5.0), client=client)
    server.shutdown()


@contract
def test_contract(service):
    model_contract(service[1])


def test_the_model_is_sent_the_given_text_and_nothing_else(service):
    form = action_schema({"type": "object", "properties": {"total": {"type": "number"}}, "required": ["total"]})
    service[1].next("the system text", "the transcript", form)
    sent = service[0].seen[-1]
    assert set(sent) == {"model", "max_tokens", "messages", "system", "output_config"}
    assert sent["system"] == "the system text"
    assert sent["messages"] == [{"role": "user", "content": "the transcript"}]


def test_cost_comes_from_the_tokens_used(service):
    assert service[1].next("s", "t", action_schema(None))[1] == pytest.approx(1.5)


@pytest.mark.parametrize("form", [{"type": "object"}, {"type": "array", "items": {}}, {"type": "array", "items": {"type": "object"}},
                                  {"type": "object", "additionalProperties": {"type": "number"}}])
def test_an_open_form_is_described_because_it_would_come_back_empty(service, form):
    service[1].next("s", "t", action_schema(form))
    sent = service[0].seen[-1]
    assert "output_config" not in sent and json.dumps(form) in sent["system"]


@pytest.mark.parametrize(("text", "stop"), [('{"action": "ans', "max_tokens"), ('{"action": "refuse"}', "schema_enforcement_failed"), ("", "end_turn")])
def test_an_unusable_reply_is_passed_on_not_guessed(service, text, stop):
    service[0].text, service[0].stop = text, stop
    assert "unreadable" in service[1].next("s", "t", action_schema(None))[0]


def test_a_declined_request_is_an_error_that_still_costs(service):
    service[0].stop = "refusal"
    with pytest.raises(ModelError, match="declined") as e:
        service[1].next("s", "t", action_schema(None))
    assert e.value.cost == pytest.approx(1.5)


def test_it_knows_the_most_a_call_can_cost(service):
    """Every token has at least one byte, so the bytes of the request are more than its tokens."""
    model, schema = service[1], action_schema(None)
    text = "ü" * 5000
    longest_reply = model.max_tokens * 5 / 1e6
    assert model.most(text, text, schema) >= (20_000 + len(json.dumps(schema))) / 1e6 + longest_reply


def test_a_reply_that_would_cost_too_much_is_cut_off_by_the_service(service):
    model, schema = service[1], action_schema(None)
    reading = model.most("s", "t", schema) - model.max_tokens * 5 / 1e6
    model.next("s", "t", schema, reading + .01)
    assert 1998 <= service[0].seen[-1]["max_tokens"] <= 2000
    asked = len(service[0].seen)
    with pytest.raises(Stop) as e:
        model.next("s", "t", schema, reading + .001)
    assert e.value.args[0] == "limit" and len(service[0].seen) == asked


def test_too_little_money_ends_the_request_without_a_call(service):
    r = Core(service[1], [], Everyone()).handle(Request(Caller("a"), "q", limits=Limits(cost_usd=.001)))
    assert (r.status, r.cost_usd, service[0].seen) == ("limit", 0, [])


def test_a_call_that_took_too_long_is_not_paid_for_twice(service):
    service[0].wait = .3
    service[1].client = service[1].client.with_options(timeout=.1)
    with pytest.raises(anthropic.APITimeoutError):
        service[1].next("s", "t", action_schema(None))
    time.sleep(.3)
    assert len(service[0].seen) == 1


def test_a_busy_service_is_asked_again_and_an_error_costs_nothing(service, monkeypatch, caplog):
    monkeypatch.setattr(claude.time, "sleep", lambda seconds: None)
    service[0].errors[:] = [429, 529]
    assert service[1].next("s", "t", action_schema(None))[0] == {"action": "refuse"}
    assert [r.args for r in caplog.records if r.name == "culver.models.claude"] == [(429,), (529,)]  # whoever runs it can see why it is slow
    for errors, calls in (([401], 1), ([500, 500, 500], 3)):
        service[0].seen.clear()
        service[0].errors[:] = errors
        with pytest.raises(ModelError) as e:
            service[1].next("s", "t", action_schema(None))
        assert e.value.cost == 0 and "127.0.0.1" not in str(e.value) and len(service[0].seen) == calls


def test_a_service_that_cannot_be_reached_costs_nothing(monkeypatch):
    monkeypatch.setattr(claude.time, "sleep", lambda seconds: None)
    client = anthropic.Anthropic(api_key="test", base_url="http://127.0.0.1:1", http_client=anthropic.DefaultHttpxClient(trust_env=False))
    with pytest.raises(ModelError) as e:
        Claude("some-model", price=(1.0, 5.0), client=client).next("s", "t", action_schema(None))
    assert e.value.cost == 0 and "127.0.0.1" not in str(e.value)


def test_the_effort_is_sent_with_and_without_a_form(service):
    model = Claude("some-model", price=(1.0, 5.0), client=service[1].client, effort="low")
    model.next("s", "t", action_schema(None))
    model.next("s", "t", {})  # a form the service cannot hold a reply to
    configs = [s["output_config"] for s in service[0].seen]
    assert [c["effort"] for c in configs] == ["low", "low"] and "format" in configs[0]


def test_thinking_can_be_switched_off(service):
    Claude("some-model", price=(1.0, 5.0), client=service[1].client, effort="none").next("s", "t", action_schema(None))
    sent = service[0].seen[-1]
    assert sent["thinking"] == {"type": "disabled"} and "effort" not in sent["output_config"]


def test_look_sends_the_picture(service, tmp_path):
    (tmp_path / "a.png").write_bytes(b"picture")
    service[0].text = "22 pieces"
    assert service[1].look(str(tmp_path / "a.png"), "how many?")[0] == "22 pieces"
    assert service[0].seen[-1]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"


def test_half_a_description_is_never_passed_on(service, tmp_path):
    (tmp_path / "a.png").write_bytes(b"picture")
    service[0].text, service[0].stop = "22 pie", "max_tokens"
    with pytest.raises(ModelError) as e:
        service[1].look(str(tmp_path / "a.png"), "how many?")
    assert e.value.cost == 1.5  # it was paid for


def test_the_most_a_look_can_cost(service, tmp_path):
    (tmp_path / "a.png").write_bytes(b"picture")
    service[0].text = "22 pieces"
    service[1].look(str(tmp_path / "a.png"), "how many?")
    # the largest picture and the longest reply that the service was allowed to give
    assert service[1].most_to_look("how many?") > (4784 * 1.0 + service[0].seen[-1]["max_tokens"] * 5.0) / 1e6
