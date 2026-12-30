import pytest
from starlette.testclient import TestClient

from backbone.channels import make_app
from backbone.core import Caller, Core, Result
from backbone.models import Scripted
from backbone.permissions import Everyone


@pytest.fixture
def web():
    core = Core(Scripted([{"action": "answer", "output": "hi", "evidence": ["r1"]}]), [], Everyone(), ["Be brief."])
    with TestClient(make_app(core, {"key-1": Caller("ana")})) as c:
        yield c


def test_ask(web):
    r = web.post("/ask", json={"question": "q"}, headers={"Authorization": "Bearer key-1"})
    assert r.status_code == 200 and r.json()["output"] == "hi" and r.json()["evidence"]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer "}])
def test_unknown_keys_are_refused(web, headers):
    assert web.post("/ask", json={"question": "q"}, headers=headers).status_code == 401


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b'"x"', b'{"question": ""}'])
def test_bad_requests(web, body):
    assert web.post("/ask", content=body, headers={"Authorization": "Bearer key-1"}).status_code == 400


def test_page(web):
    assert "<label>Question" in web.get("/").text


def post(app, body):
    with TestClient(app) as c:
        return c.post("/ask", content=body, headers={"Authorization": "Bearer key-1"})


def app_with(reply):
    return make_app(Core(Scripted(reply), [], Everyone(), ["Be brief."]), {"key-1": Caller("ana")})


FINE = {"action": "answer", "output": "hi", "evidence": ["r1"]}


@pytest.mark.parametrize("body", [b'{"question": 5}', b'{"question": "q", "limits": 3}',
                                  b'{"question": "q", "schema": "text"}', b'{"question": "q", "schema": {"type": "nonsense"}}'])
def test_more_bad_requests(body):
    assert post(app_with([FINE]), body).status_code == 400


@pytest.mark.parametrize("limits", ['{"steps": NaN, "cost_usd": NaN, "seconds": NaN}', '{"steps": 1000000}'])
def test_limits_cannot_be_raised(limits):
    never_done = {"action": "fetch", "source": "none", "input": ""}
    r = post(app_with([never_done]), '{"question": "q", "limits": ' + limits + '}')
    assert r.json()["reason"] == "stopped after 12 steps"


def test_half_a_surrogate_pair_is_still_delivered():
    r = post(app_with([{**FINE, "output": "a\ud800b"}]), b'{"question": "q"}')
    assert r.status_code == 200 and r.json()["output"] == "a?b"


def test_a_failure_tells_the_caller_nothing_private():
    class Broken(Everyone):
        def allowed(self, *a):
            raise RuntimeError("password=hunter2")

    app = make_app(Core(Scripted([FINE]), [type("S", (), {"name": "s"})()], Broken()), {"key-1": Caller("ana")})
    r = post(app, b'{"question": "q"}')
    assert r.status_code == 500 and r.json() == {"status": "error", "error": "the request could not be completed"}


@pytest.mark.parametrize(("hosts", "status"), [((), 421), (("ask.example.com",), 200)])
def test_mcp_answers_only_on_the_names_it_was_given(hosts, status):
    core = Core(Scripted([]), [], Everyone())
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    with TestClient(make_app(core, {}, hosts=hosts)) as c:
        r = c.post("/mcp", json=hello, headers={"Host": "ask.example.com", "Accept": "application/json, text/event-stream"})
        assert r.status_code == status


@pytest.mark.parametrize("schema", ['{"$ref": "#"}', '{"$schema": 5}', '{"type": "string", "format": "phone"}', "[]", "0", "true"])
def test_a_form_that_cannot_be_used_is_a_bad_request(schema):
    r = post(app_with([FINE]), '{"question": "q", "schema": ' + schema + "}")
    assert r.status_code == 400 and r.json()["error"]


def repeat(saved):
    with TestClient(make_app(Core(Scripted([]), [], Everyone()), {"key-1": Caller("ana")}, saved)) as c:
        return c.post("/run/total", headers={"Authorization": "Bearer key-1"})


def test_a_server_without_saved_answers_says_so():
    r = repeat(None)
    assert r.status_code == 404 and "no saved answers" in r.json()["error"]


def test_a_saved_answer_that_fails_tells_nothing_private():
    class Broken:
        def run(self, name, caller):
            raise RuntimeError("password=hunter2")

    r = repeat(Broken())
    assert r.status_code == 500 and r.json() == {"status": "error", "error": "the request could not be completed"}


def test_a_saved_answer_with_half_an_emoji_is_still_delivered():
    class Odd:
        def run(self, name, caller):
            return Result("answered", output="a\ud800b")

    assert repeat(Odd()).json()["output"] == "a?b"
