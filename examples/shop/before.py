"""A small online shop. Somebody reads every refund request and decides.

    uv run python examples/shop/before.py
"""
from pathlib import Path

import data
import uvicorn
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

HERE = Path(__file__).parent


def page(request):
    return FileResponse(HERE / "page.html")


def refunds(request):
    return JSONResponse(data.everything())


async def ask_for_refund(request):
    sent = await request.json()
    data.add(sent["order_id"], sent["message"])
    return JSONResponse({})


async def decide_by_hand(request):
    data.save(request.path_params["id"], (await request.json())["decision"], "Decided by hand.")
    return JSONResponse({})


async def pay(request):
    data.pay()
    return JSONResponse({})


data.fresh()

app = Starlette(routes=[
    Route("/", page),
    Route("/refunds", refunds),
    Route("/refunds", ask_for_refund, methods=["POST"]),
    Route("/refunds/{id:int}", decide_by_hand, methods=["POST"]),
    Route("/pay", pay, methods=["POST"]),
])

if __name__ == "__main__":
    uvicorn.run(app, port=8010)
