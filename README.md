# Culver

You ask. It goes, and comes back with the answer and the proof.

Culver lets people and software ask any knowledge source, with the asker's own permissions.

> A *culver* is an old English word for a dove. Noah could not go and see whether there was land, so he sent one.
> The first time it found nothing and came back empty. The next time it brought an olive leaf.

**Status: proving the idea.** This is not a finished product. Every claim is tested first, in
[`proofs/`](proofs/CLAIMS.md), and a claim without evidence counts as false.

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

See [CONTRIBUTING.md](CONTRIBUTING.md) to add to it.
