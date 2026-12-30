import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backbone.models import ClaudeCLI, OpenAICompatible, Scripted
from tests.contracts import contract, model_contract


@pytest.fixture
def chat_server():
    class H(BaseHTTPRequestHandler):
        text = '{"action": "refuse"}'

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"choices": [{"message": {"content": H.text}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield H, f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    def install(reply):
        f = tmp_path / "claude"
        f.write_text(f"#!/bin/sh\ncat > /dev/null\necho '{json.dumps(reply)}'\n")
        f.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    return install


@contract
def test_scripted():
    model_contract(Scripted([{"action": "refuse"}]))


@contract
def test_openai_compatible(chat_server):
    model_contract(OpenAICompatible(chat_server[1]))


@contract
def test_claude_cli(fake_claude):
    fake_claude({"structured_output": {"action": "refuse"}, "total_cost_usd": 0.01})
    model_contract(ClaudeCLI())


def test_a_cut_off_reply_is_passed_on_not_guessed(chat_server):
    chat_server[0].text = '{"action": "ans'
    assert "unreadable" in OpenAICompatible(chat_server[1]).next("s", "t", {})[0]


def test_a_claude_error_is_raised(fake_claude):
    fake_claude({"is_error": True, "result": "limit reached"})
    with pytest.raises(RuntimeError, match="limit reached"):
        ClaudeCLI().next("s", "t", {})
