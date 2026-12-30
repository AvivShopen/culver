"""The Claude adapter against a stand-in for the service, so no key and no money is needed."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import anthropic
import pytest

from backbone.core import action_schema
from backbone.models import Claude
from tests.contracts import contract, model_contract


@pytest.fixture
def service():
    class Service(BaseHTTPRequestHandler):
        text, stop, seen = '{"action": "refuse"}', "end_turn", []

        def do_POST(self):
            Service.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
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
    client = anthropic.Anthropic(api_key="test", base_url=f"http://127.0.0.1:{server.server_port}", max_retries=0,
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


def test_a_declined_request_is_an_error(service):
    service[0].stop = "refusal"
    with pytest.raises(RuntimeError, match="declined"):
        service[1].next("s", "t", action_schema(None))


def test_look_sends_the_picture(service, tmp_path):
    (tmp_path / "a.png").write_bytes(b"picture")
    service[0].text = "22 pieces"
    assert service[1].look(str(tmp_path / "a.png"), "how many?")[0] == "22 pieces"
    assert service[0].seen[-1]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
