# Agent backbone (working title)

One core that lets people and software ask any knowledge source, with the asker's own permissions.

**Status: proving the idea.** This is not a finished product. Every claim is tested first, in
[`proofs/`](proofs/CLAIMS.md), and a claim without evidence counts as false.

## How it works

    who is asking -> what they may see -> which knowledge -> repeated steps -> the form asked for

An answer is delivered only if it has the requested form and names the evidence it rests on.
Otherwise the caller gets a clear refusal.

| Part | Works today | Contract |
|---|---|---|
| Models | Claude (official library), any server with the common chat format | `backbone/models` |
| Knowledge | PostgreSQL, documents, web services, pictures, rules | `backbone/knowledge` |
| Permissions | settings file, OPA, any AuthZEN server | `backbone/permissions` |
| Channels | web API, web page, MCP, command line | `backbone/channels` |
| Runs | resume after a crash, save an answer and repeat it without a model | `backbone/runs.py` |

See [CONTRIBUTING.md](CONTRIBUTING.md) to add to it.
