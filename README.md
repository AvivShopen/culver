<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-white.svg">
  <img src="docs/logo-black.svg" alt="" height="96">
</picture>

# Culver

**AI agents on your own data.** You ask. It goes, and comes back with the answer and the proof.

Culver lets people and software ask any knowledge source, with the asker's own permissions.

> A *culver* is an old English word for a dove. Noah could not go and see whether there was land, so he sent one.
> The first time it found nothing and came back empty. The next time it brought an olive leaf.

**Status: early, and still proving the idea.** Every claim is tested in the open, in [`proofs/`](proofs/CLAIMS.md), with a
pass mark set beforehand. Several hold, such as permissions and answers in the form you ask for. Speed and accuracy have
not passed yet. Do not put anything behind it that must not leak.

## In your own app

A shop has refund requests, and somebody reads every one. With Culver in it, they are checked against the refund policy and
the shop's own database:

```python
from typing import Literal

from pydantic import BaseModel

from culver import Culver, Documents, SQLite

culver = Culver(SQLite("shop.db", tables=["orders", "refund_requests"]), Documents("policy"))


class Decision(BaseModel):
    decision: Literal["refund", "decline", "ask a person"]
    reason: str


answer = culver.ask("Should we accept refund request 7?", form=Decision)
```

![Eight refund requests, each with a decision and its reason](docs/shop.png)

The page is the same as before, and the whole change is 16 lines. [See the shop before and after](examples/shop).

## Try it

You need a Mac or Linux, [uv](https://docs.astral.sh/uv/) and a model.

    git clone https://github.com/culverplatform/culver && cd culver
    ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
    uv run --extra claude culver demo

It opens a small invented café in your browser. Olga owns it, Ben makes coffee in the north shop. Ask the same thing as both:

| Question | Olga | Ben |
|---|---|---|
| What does a new barista earn? | 14.20 euros an hour | Nothing he can see. It may exist but be hidden from him. |
| How much did we take in December 2026? | 32,431.30 euros | 19,079.30 euros, *shop north only* |

![The same question asked by two people](docs/two-people.png)

Every answer opens to show the exact text or rows it rests on.

### Your own files

    uv run --extra claude culver start ~/my-notes

A folder of `.md`, `.txt`, `.pdf` and `.csv` files, just for you. CSV files are asked with SQL, so sums are added up and not guessed.
With `--ollama qwen3:4b` the model runs on your machine too, and nothing leaves it.

### Your own setup

    uv run --extra claude culver new my-setup      # a copy of the café
    uv run --extra claude culver start my-setup

[`culver.toml`](culver/demo/culver.toml) holds all of it: the model, the knowledge, the people and who may see what.
A piece of knowledge looks like this, and those it is not for are not even told that it exists:

    [[knowledge]]
    name = "office"
    kind = "documents"
    folder = "office"
    for = ["owners"]

### From code

Everything the page can do, software can do too, with a key of its own:

    curl http://127.0.0.1:8000/ask -H "Authorization: Bearer owner" -H "Content-Type: application/json" -d '{
      "question": "Takings of each shop in December 2026",
      "schema": {"type": "array", "items": {"type": "object", "required": ["shop", "euros"], "additionalProperties": false,
                 "properties": {"shop": {"type": "string"}, "euros": {"type": "number"}}}}}'

`schema` is the form you want the answer in. You get exactly that, or a clear refusal. `/mcp` offers the same to AI assistants,
and `CULVER_KEY=owner uv run culver ask "..."` to a terminal.

## How it works

    who is asking -> what they may see -> which knowledge -> repeated steps -> the form asked for

An answer is delivered only if it has the requested form and names the evidence it rests on.
Otherwise the caller gets a clear refusal.

| Part | Works today | Contract |
|---|---|---|
| Models | Claude (official library), any server with the common chat format | `culver/models` |
| Knowledge | documents, CSV tables, SQLite files, PostgreSQL, web services, pictures, rules | `culver/knowledge` |
| Permissions | settings file, OPA, any AuthZEN server | `culver/permissions` |
| Channels | web API, web page, MCP, command line | `culver/channels` |
| Runs | resume after a crash, save an answer and repeat it without a model | `culver/runs.py` |

[`culver/settings.py`](culver/settings.py) shows how the parts fit together, if you would rather do it in Python. For now a server
answers only on its own machine. See [CONTRIBUTING.md](CONTRIBUTING.md) to add to it.

## Found a hole?

If someone can see what they should not, please report it privately under *Security* on this page, not in a public issue.

## Licence

[Apache 2.0](LICENSE). Some recorded results in `proofs/results` quote questions and sample rows from
[sql-eval](https://github.com/defog-ai/sql-eval) and [defog-data](https://github.com/defog-ai/defog-data), also Apache 2.0.
