import json

import pytest
from starlette.testclient import TestClient

from culver.channels import make_app
from culver.channels.server import exact
from culver.core import Caller, Core, Item, Result
from culver.models import Scripted
from culver.permissions import Everyone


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


def test_the_page_may_talk_to_this_server_only(web):
    r = web.get("/")
    assert "Your question" in r.text and "connect-src 'self'" in r.headers["content-security-policy"]


def test_the_page_can_show_its_icon(web):
    page, icon = web.get("/"), web.get("/icon.svg")
    assert 'href="icon.svg"' in page.text and "img-src 'self'" in page.headers["content-security-policy"]
    assert icon.headers["content-type"].startswith("image/svg+xml") and "<svg" in icon.text


def test_a_stranger_learns_only_the_title(web):
    assert web.get("/about").json() == {"title": "Culver", "people": []}
    assert web.get("/about", headers={"Authorization": "Bearer key-1"}).json()["you"] == "ana"


class Shelf:
    """A source with one thing on it."""
    name = "shelf"

    def describe(self, caller, allow):
        return "one thing"

    def fetch(self, caller, text, allow):
        return [Item("shelf: it", "a red book", [{"colour": "red"}])]


LOOK_AND_ANSWER = [{"action": "fetch", "source": "shelf", "input": "colour"}, {"action": "answer", "output": "red", "evidence": ["e1"]}]


def shelf(body, **headers):
    app = make_app(Core(Scripted(LOOK_AND_ANSWER), [Shelf()], Everyone()), {"key-1": Caller("ana")})
    with TestClient(app) as c:
        return c.post("/ask", json={"question": "q", **body}, headers={"Authorization": "Bearer key-1", **headers})


def test_what_was_read_is_sent_only_to_who_asks_for_it():
    assert set(shelf({}).json()["evidence"][0]) == {"id", "ref", "digest"}
    evidence, = shelf({"show_sources": True}).json()["evidence"]
    assert evidence["content"] == "a red book" and evidence["rows"] == [{"colour": "red"}]


def test_a_browser_is_shown_the_same_digits_as_were_read():
    assert exact(123456789012345678) == "123456789012345678" and exact(float("inf")) == "inf"
    assert [exact(v) for v in (2**53, 1.5, "x", None)] == [2**53, 1.5, "x", None]


def test_somebody_who_watches_sees_each_look_and_then_the_reply():
    lines = [json.loads(line) for line in shelf({}, Accept="application/x-ndjson").text.splitlines()]
    assert lines[0] == {"step": {"source": "shelf", "input": "colour"}}
    assert lines[1]["reply"]["output"] == "red" and len(lines) == 2


def test_an_unknown_key_cannot_watch_either(web):
    assert web.post("/ask", json={"question": "q"}, headers={"Accept": "application/x-ndjson"}).status_code == 401


@pytest.mark.parametrize("earlier", ["text", [1], [{"question": "q"}], [{"question": "q", "answer": 3}]])
def test_a_conversation_must_have_its_form(web, earlier):
    assert web.post("/ask", json={"question": "q", "earlier": earlier}, headers={"Authorization": "Bearer key-1"}).status_code == 400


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
