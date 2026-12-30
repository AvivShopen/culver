import asyncio
import json

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from backbone.channels import make_app
from backbone.core import Caller, Core
from backbone.models import Scripted
from backbone.permissions import Everyone


def reply(calls, system, transcript):
    return {"action": "answer", "output": transcript.split("\n")[0], "evidence": ["r1"]}


@pytest.fixture(scope="module")
def url(serve):
    keys = {"key-1": Caller("ana"), "key-2": Caller("ben")}
    with serve(make_app(Core(Scripted(reply), [], Everyone(), ["Be brief."]), keys)) as u:
        yield u


def mcp(url, key, do, mode="auto"):
    async def go():
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        async with httpx2.AsyncClient(headers=headers, trust_env=False) as http:
            async with Client(streamable_http_client(url + "/mcp", http_client=http), mode=mode) as client:
                return await do(client)

    return asyncio.run(go())


def ask(url, key, arguments, mode="auto"):
    result = mcp(url, key, lambda c: c.call_tool("ask", arguments), mode)
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


@pytest.mark.parametrize("mode", ["auto", "legacy"])  # both generations of the protocol
@pytest.mark.parametrize("key,name", [("key-1", "ana"), ("key-2", "ben")])
def test_the_header_says_who_asks(url, key, name, mode):
    assert ask(url, key, {"question": "q"}, mode)["output"] == f"REQUEST from {name}:"


@pytest.mark.parametrize("key", [None, "wrong"])
def test_unknown_keys_are_refused(url, key):
    assert ask(url, key, {"question": "q"}) == {"status": "refused", "error": "unknown access key"}


def test_a_key_passed_as_an_argument_is_not_accepted(url):
    assert ask(url, None, {"question": "q", "access_key": "key-1"})["status"] == "refused"


def test_the_model_is_not_asked_for_a_key(url):
    tool = mcp(url, "key-1", lambda c: c.list_tools()).tools[0]
    assert set(tool.input_schema["properties"]) == {"question", "schema", "limits"}


def test_empty_question(url):
    assert ask(url, "key-1", {"question": ""})["status"] == "invalid"


def test_lowered_limit(url):
    assert ask(url, "key-1", {"question": "q", "limits": {"steps": 0}})["status"] == "limit"
