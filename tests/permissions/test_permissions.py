import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backbone.core import Caller
from backbone.permissions import OPA, AuthZEN, RuleFile
from tests.contracts import contract, permission_contract

ANA, STRANGER = Caller("ana", {"groups": ["sales"]}), Caller("x")
YES = (ANA, "read", {"type": "document", "id": "a"})
NO = (STRANGER, "read", {"type": "document", "id": "a"})


@pytest.fixture
def server():
    class H(BaseHTTPRequestHandler):
        broken = None

        def do_POST(self):
            q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            q = q.get("input", q)
            user = q.get("user") or q["subject"]["id"]
            action = q["action"] if isinstance(q["action"], str) else q["action"]["name"]
            ok = (user, action, q["resource"]["type"]) == ("ana", "read", "document")
            body = H.broken or json.dumps({"decision": ok, "result": ok}).encode()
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


@contract
def test_rule_file():
    permission_contract(RuleFile([{"groups": ["sales"], "action": "read", "type": "document", "ids": ["a"]}]), YES, NO)


GRANT = {"groups": ["hr"], "action": "read", "type": "document", "ids": ["hr-handbook"]}


@pytest.mark.parametrize("wrong", [{"ids": "hr-handbook"}, {"groups": "hr"}, {"ids": [7]}, {"groups": None}, {"type": ["document"]}, {"except": ["hr"]}])
def test_a_rule_file_with_a_mistake_is_refused(wrong):
    with pytest.raises(ValueError, match="permission 2 in the settings file") as e:
        RuleFile([GRANT, {**GRANT, **wrong}])
    assert next(iter(wrong)) in str(e.value) or "exactly these parts" in str(e.value)


def test_a_rule_file_with_a_missing_part_is_refused():
    with pytest.raises(ValueError, match="exactly these parts"):
        RuleFile([{k: v for k, v in GRANT.items() if k != "ids"}])


def test_a_single_group_sent_as_text_is_one_group():
    rules = RuleFile([GRANT, {**GRANT, "groups": ["h"], "ids": ["secret"]}])
    hal = Caller("hal", {"groups": "hr"})
    assert rules.allowed(hal, "read", {"type": "document", "id": "hr-handbook"})
    assert not rules.allowed(hal, "read", {"type": "document", "id": "secret"})
    assert not rules.allowed(Caller("x", {"groups": None}), "read", {"type": "document", "id": "hr-handbook"})


@contract
@pytest.mark.parametrize("kind", [AuthZEN, OPA])
def test_servers(server, kind):
    permission_contract(kind(server[1]), YES, NO)


@pytest.mark.parametrize("kind", [AuthZEN, OPA])
@pytest.mark.parametrize("body", [b"", b"yes", b'{"decision": "true", "result": 1}', b"{}", b"[]"])
def test_an_unclear_reply_means_no(server, kind, body):
    server[0].broken = body or b" "
    assert kind(server[1]).allowed(*YES) is False


@pytest.mark.parametrize("kind", [AuthZEN, OPA])
def test_no_server_means_no(kind):
    assert kind("http://127.0.0.1:9").allowed(*YES) is False
