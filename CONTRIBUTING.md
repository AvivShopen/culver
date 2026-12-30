# Contributing

## Where things go

Every request takes one path, in `backbone/core.py`. Everything else is a feature that plugs into it:
models, kinds of knowledge, permission systems, channels and saved runs. `features.toml` lists each
feature, the files it owns and where its tests are.

Work on one feature at a time and stay inside its files. That is what lets many people build at once.
If you need a change in the core, make that a separate change first.

## Adding an adapter

1. Read the contract at the top of the package, such as `backbone/knowledge/__init__.py`.
2. Write the adapter in its own file and add it to `features.toml`.
3. Add `tests/<feature>/` and call the shared contract from `tests/contracts.py`. Mark it `@contract`.
4. Add tests for what is special about it, above all for who may *not* see something.

## Checks

    python scripts/check.py <feature>     while you work
    python scripts/check.py --changed     before you push: only the features you changed
    python scripts/check.py --all         only when the version changes

A feature must finish within 60 seconds and everything within 5 minutes. A slower run fails, so the
project stays fast as it grows. Tests need PostgreSQL 16; set `BACKBONE_PG` to its host and port.
Tests never call a paid model. Checks that do live in `proofs/`.

## Proofs

`proofs/CLAIMS.md` lists what this project claims, with a pass mark for each claim. A claim without
evidence counts as false. If you change something a claim depends on, run its proof again. Pass marks
are not changed after a result is seen. Every run is kept in `proofs/results/history.jsonl`.

## Libraries

Before adding one, check its licence, its last release, its known security holes and who maintains it,
and write what you found in the pull request. Prefer a few lines of our own over a small dependency.

## Style

Plain code that a stranger can read. Comments say why, not what. Personal and AI-assistant files are
not part of the project and are ignored by git.
