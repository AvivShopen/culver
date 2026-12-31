"""The same online shop. Culver reads every refund request, checks it against the policy and decides.

    uv run --extra claude python examples/shop/after.py
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import data
import uvicorn
from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from culver import Culver, Documents, SQLite

HERE = Path(__file__).parent


class Decision(BaseModel):
    decision: Literal["refund", "decline", "ask a person"]
    reason: str


def decide(request_id):
    answer = culver.ask(f"Should we accept refund request {request_id}? Say why in at most 12 words.", form=Decision)
    if answer.status == "answered":
        data.run("update refund_requests set decision = ?, reason = ? where id = ? and decision is null",
                 answer.output.decision, answer.output.reason, request_id)  # a person may have been faster


def page(request):
    return FileResponse(HERE / "page.html")


def refunds(request):
    return JSONResponse(data.everything())


async def ask_for_refund(request):
    sent = await request.json()
    background.submit(decide, data.add(sent["order_id"], sent["message"]))
    return JSONResponse({})


async def decide_by_hand(request):
    data.save(request.path_params["id"], (await request.json())["decision"], "Decided by hand.")
    return JSONResponse({})


async def pay(request):
    data.pay()
    return JSONResponse({})


data.fresh()
culver = Culver(SQLite(data.FILE, tables=["orders", "refund_requests"]), Documents(HERE / "policy"))
background = ThreadPoolExecutor()
background.map(decide, data.waiting())

app = Starlette(routes=[
    Route("/", page),
    Route("/refunds", refunds),
    Route("/refunds", ask_for_refund, methods=["POST"]),
    Route("/refunds/{id:int}", decide_by_hand, methods=["POST"]),
    Route("/pay", pay, methods=["POST"]),
])

if __name__ == "__main__":
    uvicorn.run(app, port=8010)
