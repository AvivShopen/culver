# Culver

You ask. It goes, and comes back with the answer and the proof.

Culver lets people and software ask any knowledge source, with the asker's own permissions.

> A *culver* is an old English word for a dove. Noah could not go and see whether there was land, so he sent one.
> The first time it found nothing and came back empty. The next time it brought an olive leaf.

**Status: early, and still proving the idea.** Every claim is tested in the open, in [`proofs/`](proofs/CLAIMS.md), with a
pass mark set beforehand. Several hold, such as permissions and answers in the form you ask for. Speed and accuracy have
not passed yet. Do not put anything behind it that must not leak.

## Try it

You need [uv](https://docs.astral.sh/uv/) and a model.

    git clone https://github.com/AvivShopen/culver && cd culver
    ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
    uv run --extra claude examples/try_it.py

It opens a small invented café on your own machine. Ask *"What does a new barista earn?"* twice, as two people:

| Key | Answer |
|---|---|
| `owner` | 14.20 euros an hour (rising to 15.80 euros an hour after six months). *Evidence: documents: wages (Wages)* |
| `barista` | *refused:* ... found nothing you can see ... The pay information may exist but be hidden from your access level. |

Then ask your own notes, or use a model on your own machine so that nothing leaves it:

    uv run --extra claude examples/try_it.py ~/my-notes     # .md and .txt files
    uv run examples/try_it.py --ollama qwen3:4b

## How it works

    who is asking -> what they may see -> which knowledge -> repeated steps -> the form asked for

An answer is delivered only if it has the requested form and names the evidence it rests on.
Otherwise the caller gets a clear refusal.

| Part | Works today | Contract |
|---|---|---|
| Models | Claude (official library), any server with the common chat format | `culver/models` |
| Knowledge | PostgreSQL, documents, web services, pictures, rules | `culver/knowledge` |
| Permissions | settings file, OPA, any AuthZEN server | `culver/permissions` |
| Channels | web API, web page, MCP, command line | `culver/channels` |
| Runs | resume after a crash, save an answer and repeat it without a model | `culver/runs.py` |

[`examples/try_it.py`](examples/try_it.py) shows how the parts fit together. See [CONTRIBUTING.md](CONTRIBUTING.md) to add to it.

## Found a hole?

If someone can see what they should not, please report it privately under *Security* on this page, not in a public issue.

## Licence

[Apache 2.0](LICENSE). Some recorded results in `proofs/results` quote questions and sample rows from
[sql-eval](https://github.com/defog-ai/sql-eval) and [defog-data](https://github.com/defog-ai/defog-data), also Apache 2.0.
