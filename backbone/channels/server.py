"""Web API, web page and MCP, in one app."""
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import replace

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
FAILED = {"status": "error", "error": "the request could not be completed"}


def problem_with(body):
    """What is wrong with a request, or None."""
    if not isinstance(body, dict) or not isinstance(body.get("question"), str) or not body["question"]:
        return "send JSON with a question"
    if not isinstance(body.get("limits") or {}, dict):
        return "limits must be an object"
    if not isinstance(body.get("schema") or {}, dict):
        return "schema must be an object"


def sendable(result):
    """A model can produce half an emoji, which cannot be sent as UTF-8."""
    return json.loads(json.dumps(result.public(), ensure_ascii=False).encode("utf-8", "replace"))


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
        result = core.handle(Request(caller, body["question"], body.get("schema"), replace(top, **lim)))
        if result.status == "invalid" and not result.model_calls:  # the form cannot be used
            return 400, {"status": "invalid", "error": result.reason}
        return 200, sendable(result)
    except Exception:  # details go to the server log, not to the caller
        log.exception("request failed")
        return 500, FAILED


def repeat(saved, caller, name):
    """Run a saved answer. Returns an HTTP status and the reply."""
    if not caller:
        return 401, UNKNOWN_KEY
    if not saved:
        return 404, {"status": "invalid", "error": "this server has no saved answers"}
    try:
        return 200, sendable(saved.run(name, caller))
    except Exception:
        log.exception("saved answer failed")
        return 500, FAILED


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
        status, reply = await run_in_threadpool(repeat, saved, who(request.headers), request.path_params["name"])
        return JSONResponse(reply, status)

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
