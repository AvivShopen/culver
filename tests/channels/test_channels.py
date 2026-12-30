import pytest
from starlette.testclient import TestClient

from backbone.channels import make_app
from backbone.core import Caller, Core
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
