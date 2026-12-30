"""Web API, web page and MCP, in one app."""
import json
from contextlib import asynccontextmanager
from dataclasses import replace

from mcp.server import MCPServer
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Mount, Route

from ..core import Limits, Request
from .page import PAGE


def answer(core, caller, body):
    lim = {k: v for k, v in (body.get("limits") or {}).items() if k in ("steps", "seconds", "cost_usd") and isinstance(v, (int, float))}
    top = Limits()  # a caller may lower the limits, never raise them
    lim = {k: min(v, getattr(top, k)) for k, v in lim.items()}
    return core.handle(Request(caller, str(body["question"]), body.get("schema"), replace(top, **lim))).public()


def make_app(core, keys, saved=None):
    """keys: access key -> Caller. A real deployment would check a login token here instead."""

    def who(request):
        return keys.get(request.headers.get("authorization", "").removeprefix("Bearer "))

    async def ask(request):
        caller = who(request)
        if not caller:
            return JSONResponse({"status": "refused", "error": "unknown access key"}, 401)
        try:
            body = json.loads(await request.body())
            assert isinstance(body, dict) and body.get("question")
        except (ValueError, AssertionError):
            return JSONResponse({"status": "invalid", "error": "send JSON with a question"}, 400)
        return JSONResponse(await run_in_threadpool(answer, core, caller, body))

    async def run(request):
        caller = who(request)
        if not caller:
            return JSONResponse({"status": "refused", "error": "unknown access key"}, 401)
        return JSONResponse((await run_in_threadpool(saved.run, request.path_params["name"], caller)).public())

    tools = MCPServer("backbone")

    @tools.tool(name="ask", description="Ask a question. Returns the answer with its evidence.")
    async def ask_tool(question: str, access_key: str, schema: dict | None = None) -> dict:
        caller = keys.get(access_key)
        if not caller:
            return {"status": "refused", "error": "unknown access key"}
        return await run_in_threadpool(answer, core, caller, {"question": question, "schema": schema})

    mcp_app = tools.streamable_http_app()

    @asynccontextmanager
    async def life(app):
        async with tools.session_manager.run():
            yield

    async def page(_):
        return HTMLResponse(PAGE)

    return Starlette(lifespan=life, routes=[Route("/", page), Route("/ask", ask, methods=["POST"]),
                                            Route("/run/{name}", run, methods=["POST"]), Mount("/", mcp_app)])
