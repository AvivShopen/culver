"""Web API, web page and MCP, in one app."""
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import replace

import jsonschema
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Mount, Route

from ..core import Limits, Request
from .page import PAGE

log = logging.getLogger(__name__)

UNKNOWN_KEY = {"status": "refused", "error": "unknown access key"}


def problem_with(body):
    """What is wrong with a request, or None."""
    if not isinstance(body, dict) or not isinstance(body.get("question"), str) or not body["question"]:
        return "send JSON with a question"
    if not isinstance(body.get("limits") or {}, dict):
        return "limits must be an object"
    schema = body.get("schema")
    if schema is not None:
        try:
            require_schema(schema)
        except Exception:  # jsonschema raises several kinds of error for a broken schema
            return "schema is not a JSON schema"


def require_schema(schema):
    if not isinstance(schema, dict):
        raise TypeError("not an object")
    jsonschema.validators.validator_for(schema).check_schema(schema)


def answer(core, caller, body):
    """The one way in for every channel. Returns an HTTP status and the reply."""
    if not caller:
        return 401, UNKNOWN_KEY
    if problem := problem_with(body):
        return 400, {"status": "invalid", "error": problem}
    top = Limits()  # a caller may lower the limits, never raise them; "<" also drops NaN
    lim = {k: v for k, v in (body.get("limits") or {}).items()
           if k in ("steps", "seconds", "cost_usd") and isinstance(v, (int, float)) and v < getattr(top, k)}
    try:
        result = core.handle(Request(caller, body["question"], body.get("schema"), replace(top, **lim))).public()
        # a model can produce half of a surrogate pair, which cannot be sent as UTF-8
        return 200, json.loads(json.dumps(result, ensure_ascii=False).encode("utf-8", "replace"))
    except Exception:  # details go to the server log, not to the caller
        log.exception("request failed")
        return 500, {"status": "error", "error": "the request could not be completed"}


def make_app(core, keys, saved=None, hosts=()):
    """keys: access key -> Caller. A real deployment would check a login token here instead.
    hosts: the public names of this server. Without them MCP answers only on this machine."""

    def who(headers):
        return keys.get((headers or {}).get("authorization", "").removeprefix("Bearer "))

    async def ask(request):
        try:
            body = json.loads(await request.body())
        except (ValueError, RecursionError):
            body = None
        status, reply = await run_in_threadpool(answer, core, who(request.headers), body)
        return JSONResponse(reply, status)

    async def run(request):
        caller = who(request.headers)
        if not caller:
            return JSONResponse(UNKNOWN_KEY, 401)
        return JSONResponse((await run_in_threadpool(saved.run, request.path_params["name"], caller)).public())

    tools = MCPServer("backbone")

    # The key comes from the HTTP header, so the model that calls this tool never sees it.
    @tools.tool(name="ask", description="Ask a question. Returns the answer with its evidence.")
    async def ask_tool(question: str, context: Context, schema: dict | None = None, limits: dict | None = None) -> dict:
        body = {"question": question, "schema": schema, "limits": limits}
        return (await run_in_threadpool(answer, core, who(context.headers), body))[1]

    public = TransportSecuritySettings(allowed_hosts=list(hosts), allowed_origins=[f"https://{h}" for h in hosts]) if hosts else None
    mcp_app = tools.streamable_http_app(transport_security=public)

    @asynccontextmanager
    async def life(app):
        async with tools.session_manager.run():
            yield

    async def page(_):
        return HTMLResponse(PAGE)

    return Starlette(lifespan=life, routes=[Route("/", page), Route("/ask", ask, methods=["POST"]),
                                            Route("/run/{name}", run, methods=["POST"]), Mount("/", mcp_app)])
