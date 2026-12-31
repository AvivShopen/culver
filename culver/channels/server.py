"""Web API, web page and MCP, in one app."""
import asyncio
import json
import logging
import math
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.resources import files

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route

from ..core import Job, Limits, Request

log = logging.getLogger(__name__)

UNKNOWN_KEY = {"status": "refused", "error": "unknown access key"}
FAILED = {"status": "error", "error": "the request could not be completed"}
PAGE = (files(__package__) / "page.html").read_text(encoding="utf-8")
ICON = (files(__package__) / "icon.svg").read_text(encoding="utf-8")
# The page may talk to this server only, so even a mistake in it could not send an answer anywhere else.
PAGE_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; "
                                           "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer"}
LINES = "application/x-ndjson"


def problem_with(body):
    """What is wrong with a request, or None."""
    if not isinstance(body, dict) or not isinstance(body.get("question"), str) or not body["question"]:
        return "send JSON with a question"
    if not isinstance(body.get("limits") or {}, dict):
        return "limits must be an object"
    if not isinstance(body.get("schema") or {}, dict):
        return "schema must be an object"
    earlier = body.get("earlier")
    if earlier is not None and not (isinstance(earlier, list) and all(
            isinstance(e, dict) and isinstance(e.get("question"), str) and isinstance(e.get("answer"), str) for e in earlier)):
        return "earlier must be a list of objects with a question and an answer"


def sendable(result):
    """A model can produce half an emoji, which cannot be sent as UTF-8."""
    return json.loads(json.dumps(result.public(), ensure_ascii=False).encode("utf-8", "replace"))


def exact(value):
    """A browser would show 123456789012345678 as ...680, and cannot read an infinite number at all, so both go as text."""
    if isinstance(value, int) and abs(value) > 2**53 or isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def with_sources(reply, result):
    """The reply with what was read for each piece of its evidence. This person may see all of it, or it would not be there."""
    items = [item for step in result.steps for item in step.get("items", ())]
    read = {f"e{n}": {"content": item["content"][:4000],
                      "rows": [{k: exact(v) for k, v in row.items()} for row in (item["rows"] or [])[:50]]}
            for n, item in enumerate(items, 1)}
    return {**reply, "evidence": [e | read.get(e["id"], {}) for e in reply["evidence"]]}


def answer(core, caller, body, notice=None):
    """The one way in for every channel. Returns an HTTP status and the reply.
    notice: called with what is going on while the answer is not there yet."""
    if not caller:
        return 401, UNKNOWN_KEY
    if problem := problem_with(body):
        return 400, {"status": "invalid", "error": problem}
    top = Limits()  # a caller may lower the limits, never raise them; "<" also drops NaN
    lim = {k: v for k, v in (body.get("limits") or {}).items()
           if k in ("steps", "seconds", "cost_usd") and isinstance(v, (int, float)) and v < getattr(top, k)}
    try:
        told = body.get("earlier")  # an empty list is the beginning of a conversation, and nothing at all is a single question
        earlier = None if told is None else tuple((e["question"], e["answer"]) for e in told)
        result = core.handle(Request(caller, body["question"], body.get("schema"), replace(top, **lim), earlier=earlier, notice=notice))
        if result.status == "invalid" and not result.model_calls:  # the form cannot be used
            return 400, {"status": "invalid", "error": result.reason}
        return 200, with_sources(sendable(result), result) if body.get("show_sources") is True else sendable(result)
    except Exception:  # details go to the server log, not to the caller
        log.exception("request failed")
        return 500, FAILED


async def answer_in_lines(core, caller, body):
    """The same answer for somebody who watches: a line of JSON for each look into a source, and the reply as the last one."""
    loop, lines = asyncio.get_running_loop(), asyncio.Queue()

    def tell(line):
        loop.call_soon_threadsafe(lines.put_nowait, line)

    Job(lambda: tell({"reply": answer(core, caller, body, lambda step: tell({"step": step}))[1]}))
    line = {}
    while "reply" not in line:
        line = await lines.get()
        yield json.dumps(line, default=str) + "\n"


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


def make_app(core, keys, saved=None, hosts=(), about=None):
    """keys: access key -> Caller. A real deployment would check a login token here instead.
    hosts: the public names of this server. Without them MCP answers only on this machine.
    about: what the page shows: {"title", "about", "examples"} and "people", as [{"name", "role", "key"}], if everybody who
    opens the page may be any of them. That is only for trying things out."""
    about = {"title": "Culver", "about": "", "examples": [], "people": [], **(about or {})}

    def who(headers):
        return keys.get((headers or {}).get("authorization", "").removeprefix("Bearer "))

    async def ask(request):
        try:
            body = json.loads(await request.body())
        except (ValueError, RecursionError):
            body = None
        caller = who(request.headers)
        if LINES in request.headers.get("accept", "") and caller and not problem_with(body):
            return StreamingResponse(answer_in_lines(core, caller, body), media_type=LINES, headers={"Cache-Control": "no-store"})
        status, reply = await run_in_threadpool(answer, core, caller, body)
        return JSONResponse(reply, status)

    async def run(request):
        status, reply = await run_in_threadpool(repeat, saved, who(request.headers), request.path_params["name"])
        return JSONResponse(reply, status)

    tools = MCPServer("culver")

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
        return HTMLResponse(PAGE, headers=PAGE_HEADERS)

    async def icon(_):
        return Response(ICON, media_type="image/svg+xml", headers=PAGE_HEADERS)

    async def tell_about(request):
        """What the page needs to start. Somebody without a key learns only the title."""
        caller = who(request.headers)
        known = {"you": caller.id, "about": about["about"], "examples": about["examples"]} if caller else {}
        return JSONResponse({"title": about["title"], "people": about["people"], **known}, headers={"Cache-Control": "no-store"})

    return Starlette(lifespan=life, routes=[Route("/", page), Route("/icon.svg", icon), Route("/about", tell_about),
                                            Route("/ask", ask, methods=["POST"]), Route("/run/{name}", run, methods=["POST"]),
                                            Mount("/", mcp_app)])
