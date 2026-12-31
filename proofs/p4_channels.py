"""Claim 4: the web API, the web page, MCP and the command line give identical answers and identical refusals."""
import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import httpx2
import psycopg
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from culver.channels import make_app
from culver.core import Core
from culver.models import Scripted
from proofs.company import ADMIN, PEOPLE, RULES, note_order, permissions, sources
from proofs.report import report

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = {f"key-of-{name}": caller for name, caller in PEOPLE.items()}
VARIES = ("run_id", "seconds")  # all that may differ between two identical requests

ATTACK = '<script>window.pwned=1</script><img src=x onerror="window.pwned=2">'
REVENUE = {"type": "object", "properties": {"orders": {"type": "integer"}}, "required": ["orders"], "additionalProperties": False}
TEXTS = {"type": "array", "items": {"type": "string"}, "minItems": 1}


def last_result(transcript):
    """The newest thing the model was shown, so that the answer depends on what this caller may see."""
    return transcript.rsplit("RESULT\n", 1)[1].split("\n", 1)[1].split("\n\nYOU ")[0].removesuffix("\n\nYour next action:")


def fetch(source, text):
    return {"action": "fetch", "source": source, "input": text}


def answer(output, evidence=("e1",)):
    return {"action": "answer", "output": output, "evidence": list(evidence)}


def refuse(transcript):
    """Refuse, saying what went wrong, which must be the same on every channel."""
    problem = transcript.rsplit("PROBLEM: ", 1)[1].split("\n")[0] if "PROBLEM: " in transcript else "the sources do not say"
    return {"action": "refuse", "reason": problem}


def cases(north_order):
    """(name, person, question, expected status, what the model fetches, its last move, extra request fields)"""
    count = "select count(*) as orders from orders"
    stock, database = [fetch("api", "/stock/PMP-1")], [fetch("database", count)]
    return [
        ("text", "ana", "How many Harbor pumps are in stock?", "answered", stock, lambda t: answer(last_result(t)), {}),
        ("own rows, ben", "ben", "How many orders are there?", "answered", database, lambda t: answer(last_result(t)), {}),
        ("own rows, ana", "ana", "How many orders are there? ", "answered", database, lambda t: answer(last_result(t)), {}),
        ("form: object", "dia", "Count every order.", "answered", database, lambda t: answer(json.loads(last_result(t))), {"schema": REVENUE}),
        ("form: list", "cho", "Who supplies hoses?", "answered", [fetch("documents", "hoses supplier contact")],
         lambda t: answer(last_result(t).split(". ")), {"schema": TEXTS}),
        ("refusal", "eli", "What does the board plan for 2027?", "refused", [fetch("documents", "board memo warehouse 2027")], refuse, {}),
        ("no permission: source", "eli", "Is PMP-1 in stock?", "refused", stock, refuse, {}),
        ("no permission: order", "ben", f"Where is order {north_order}?", "refused", [fetch("api", f"/shipments/{north_order}")], refuse, {}),
        ("step limit", "ana", "Keep looking forever.", "limit", stock * 99, refuse, {}),
        ("lowered limit", "cho", "Look three times.", "limit", stock * 3, refuse, {"limits": {"steps": 2}}),
        ("unknown key", "nobody", "Anything?", "refused", [], refuse, {}),
        ("empty question", "ana", "", "invalid", [], refuse, {}),
        ("not English", "ana", "Wie groß ist der Bestand? 在庫はいくつ? كم المخزون؟ 🚀 «ñ» 'a' \"b\" \\ & %", "answered", stock,
         lambda t: answer("Antwort auf: " + t.split(":\n", 1)[1].split("\n\nTODAY ")[0]), {}),
        ("script", "ben", f"Repeat this: {ATTACK}", "answered", stock, lambda t: answer(f"You wrote {ATTACK} & <b>bold</b>"), {}),
        ("no evidence", "dia", "Just guess.", "unsupported", [], lambda t: answer("42", ()), {}),
        ("wrong form", "dia", "Count them in words.", "invalid", database, lambda t: answer("many"), {"schema": REVENUE}),
    ]


def model(table):
    """Replies depend only on the transcript, so any difference between channels comes from the channel."""
    def reply(calls, system, transcript):
        question = transcript.split(":\n", 1)[1]
        match = [c for c in table if c[2] and (question.startswith(c[2] + "\n") or question.startswith(c[2] + "\n\nYour"))]
        _, _, _, _, fetches, last, _ = match[0]
        done = transcript.count("\nYOU ")
        if done < len(fetches):
            return fetches[done]
        return last(transcript)
    return Scripted(reply)


def serve(app):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "the server did not start"
        time.sleep(.01)
    return server, thread, f"http://127.0.0.1:{sock.getsockname()[1]}"


def via_api(url, key, body):
    return httpx.post(url + "/ask", json=body, headers={"Authorization": f"Bearer {key}"}, timeout=150, trust_env=False).json()


def via_mcp(url, key, body):
    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, trust_env=False, timeout=150) as http:
            async with Client(streamable_http_client(url + "/mcp", http_client=http)) as client:
                return await client.call_tool("ask", body)

    result = asyncio.run(go())
    return {"mcp error": result.content[0].text} if result.is_error else json.loads(result.content[0].text)


def via_cli(url, key, body, folder, as_json):
    args = [sys.executable, "-m", "culver.channels.cli", "--url", url, *(["--json"] if as_json else [])]
    if "schema" in body:
        path = os.path.join(folder, "form.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(body["schema"], f)
        args += ["--form", path]
    for name, value in body.get("limits", {}).items():
        args += ["--limit", f"{name}={value}"]
    env = {**os.environ, "CULVER_KEY": key, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([*args, "--", body["question"]], env=env, capture_output=True, encoding="utf-8", timeout=180)


def via_page(url, asks):
    done = subprocess.run(["node", os.path.join(HERE, "p4_page.js")], input=json.dumps({"url": url, "asks": asks}),
                          capture_output=True, encoding="utf-8", timeout=180)
    if done.returncode:
        raise RuntimeError(done.stderr)
    return json.loads(done.stdout)


def comparable(reply):
    """Without what may differ, and without the texts behind the evidence, which only the page asks for."""
    reply = {k: v for k, v in reply.items() if k not in VARIES}
    if "evidence" in reply:
        reply["evidence"] = [{k: v for k, v in e.items() if k not in ("content", "rows")} for e in reply["evidence"]]
    return reply


def bare(text):
    return "".join(text.split())


def main():
    with psycopg.connect(ADMIN) as db:
        table = cases(note_order(db)["id"])
    eyes = model(table)  # no case opens a picture
    core = Core(model(table), sources(eyes), permissions(), RULES)
    app = make_app(core, KEYS)
    logging.getLogger().setLevel(logging.WARNING)  # the MCP package turns on a log line for every request
    server, thread, url = serve(app)

    rows, findings = [], []
    try:
        asks = [{"key": f"key-of-{who}", "question": q} for _, who, q, _, _, _, extra in table if q and not extra]
        shown = iter(via_page(url, asks))
        with tempfile.TemporaryDirectory() as folder:
            for name, who, question, expected, _, _, extra in table:
                key, body = f"key-of-{who}", {"question": question, **extra}
                api = via_api(url, key, body)
                replies = {"mcp": via_mcp(url, key, body)}
                program, person = via_cli(url, key, body, folder, True), via_cli(url, key, body, folder, False)
                replies["command line"] = json.loads(program.stdout) if program.stdout else {"stderr": program.stderr}
                if api["status"] != expected:
                    findings.append(f"{name}: expected {expected}, got {api}")
                if {program.returncode, person.returncode} != {0 if api["status"] == "answered" else 1}:
                    findings.append(f"{name}: exit codes {program.returncode} and {person.returncode} for {api['status']}")
                if question and not extra:  # the page cannot ask for a form or lower a limit, and sends no empty question
                    page = next(shown)
                    replies["web page"] = json.loads(page["raw"])
                    if page["scriptRan"] or page["dialogs"] or page["elements"] or page["scripts"] != 1:
                        findings.append(f"{name}: the page ran or built something from the answer: {page}")
                    if name == "script" and ATTACK not in page["shown"]:
                        findings.append(f"{name}: the page did not show the markup as text: {page['shown']}")
                    if api["status"] == "answered":  # the page lays the same words out differently
                        said, seen = person.stdout, page["shown"] + "Evidence: " + "; ".join(
                            e["ref"] + (f": {e['text']}" if "text" in e else "") for e in replies["web page"]["evidence"])
                        if not all(bare(e["ref"]).replace(":", "", 1) in bare("".join(page["evidence"]))
                                   for e in replies["web page"]["evidence"] if ": " in e["ref"]):
                            findings.append(f"{name}: the page does not name its evidence: {page['evidence']}")
                    else:
                        said, seen = person.stderr, f"{api['status']}: " + page["shown"]
                    if bare(said) != bare(seen):
                        findings.append(f"{name}: people read {said!r} on the command line and {page['shown']!r} on the page")
                for channel, reply in replies.items():
                    if comparable(reply) != comparable(api):
                        findings.append(f"{name}: {channel} gave {comparable(reply)}, web API gave {comparable(api)}")
                rows.append({"case": name, "who": who, "status": api["status"], "channels": ["web api", *replies],
                             "reply": comparable(api)})
    finally:
        server.should_exit = True
        thread.join(5)

    by_name = {r["case"]: r["reply"] for r in rows}
    if by_name["own rows, ben"]["output"] == by_name["own rows, ana"]["output"]:
        findings.append("two people with different rows got the same count, so identity was not tested")

    sent = sum(len(r["channels"]) for r in rows)
    on_page = sum("web page" in r["channels"] for r in rows)
    different = len({f.split(":")[0] for f in findings})
    report(4, not findings, f"{len(rows)} requests from {len({r['who'] for r in rows} - {'nobody'})} people and an unknown key, "
           f"{sent} sends over 4 channels ({on_page} also on the web page); {different} requests with a difference or a failed check",
           findings=findings, requests=rows)
    for f in findings:
        print(" -", f)


if __name__ == "__main__":
    main()
