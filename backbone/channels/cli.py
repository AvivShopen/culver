"""Ask a running server from the command line.

    BACKBONE_KEY=... python -m backbone.channels.cli "How many pumps are in stock?"

The access key comes only from the environment: other users of a machine can read a program's arguments.
Exit code: 0 answered, 1 no answer, 2 the server could not be asked.
"""
import argparse
import json
import os
import sys
import unicodedata

import httpx

LOCAL = ("127.0.0.1", "localhost", "::1")


def limit(text):
    name, _, value = text.partition("=")
    number = json.loads(value)  # keeps 2 a whole number, as the other channels send it
    if name not in ("steps", "seconds", "cost_usd") or not isinstance(number, (int, float)):
        raise argparse.ArgumentTypeError("use steps=N, seconds=N or cost_usd=N")
    return name, number


def printable(text):
    """An answer must not be able to control the terminal."""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")


def post(url, key, body):
    local = httpx.URL(url).host in LOCAL  # never send a local request, with its key, through a proxy
    reply = httpx.post(url.rstrip("/") + "/ask", json=body, headers={"Authorization": f"Bearer {key}"},
                       timeout=150, trust_env=not local)
    data = reply.json()
    if not isinstance(data, dict) or "status" not in data:
        raise ValueError(f"HTTP {reply.status_code} is not an answer")
    return data


def main(argv=None):
    p = argparse.ArgumentParser(prog="backbone.channels.cli", description="Ask a running server a question.")
    p.add_argument("question")
    p.add_argument("--url", default=os.environ.get("BACKBONE_URL", "http://127.0.0.1:8000"))
    p.add_argument("--form", metavar="FILE", help="JSON schema that the answer must have")
    p.add_argument("--limit", metavar="NAME=VALUE", action="append", type=limit, help="lower a limit, such as steps=3")
    p.add_argument("--json", action="store_true", help="print the whole reply as JSON")
    args = p.parse_args(argv)
    key = os.environ.get("BACKBONE_KEY")
    if not key:
        p.error("set the access key in the environment variable BACKBONE_KEY")

    body = {"question": args.question}
    if args.limit:
        body["limits"] = dict(args.limit)
    try:
        if args.form:
            with open(args.form, encoding="utf-8") as f:
                body["schema"] = json.load(f)
        data = post(args.url, key, body)
    except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL) as e:
        print(f"error: {printable(str(e))}", file=sys.stderr)
        return 2

    answered = data["status"] == "answered"
    if args.json:
        print(json.dumps(data))  # plain ASCII, so it survives any terminal or pipe
    elif answered:
        output = data["output"] if isinstance(data["output"], str) else json.dumps(data["output"], indent=2, ensure_ascii=False)
        evidence = "; ".join(e["ref"] + (f": {e['text']}" if "text" in e else "") for e in data["evidence"])
        print(printable(f"{output}\n\nEvidence: {evidence}"))
    else:
        print(printable(f"{data['status']}: {data.get('reason') or data.get('error') or ''}"), file=sys.stderr)
    return 0 if answered else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
