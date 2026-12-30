"""Run the checks a change needs, and no more.

  check.py postgres models     these features
  check.py --changed [BASE]    what changed since BASE (default: what was there before); everything if the version changed
  check.py --all               everything; meant for version changes

A change to a file of no feature (dependencies, this list of features, the workflow) or to a feature marked
"contracts" also runs the core tests and the short contract tests of every other feature.

Fails when a test fails, when a time limit in features.toml is passed, when a feature has no tests or no files,
when a file belongs to no feature, or when a file that should stay private is tracked by git or is in its history.
"""
import fnmatch
import pathlib
import re
import subprocess
import sys
import time
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = tomllib.loads((ROOT / "features.toml").read_text())
FEATURES, LIMITS = CONFIG["features"], CONFIG["limits"]
# Matched against every folder and file name in a path, whatever its case.
PRIVATE = ["claude*.md", "agents.md", "gemini.md", "copilot-instructions.md", ".claude", ".cursor", ".cursorrules",
           ".windsurfrules", ".clinerules", ".aider*", ".mcp.json", ".env", ".env.*", "*.pem"]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, encoding="utf-8", errors="surrogateescape").stdout


def git_maybe(*args):
    """The answer of git, or None when there is none, such as for a commit that is not here."""
    try:
        return git(*args).strip()
    except subprocess.CalledProcessError:
        return None


def paths(*args):
    """File names from git, exactly as they are: without -z, names with accents or spaces come out changed."""
    return [p for p in (p.strip("\n") for p in git(*args, "-z").split("\0")) if p]


def owners(path, features):
    return {name for name, f in features.items()
            if path.startswith(f"tests/{name}/") or any(path == x or (x.endswith("/") and path.startswith(x)) for x in f["files"])}


def private(path):
    return any(fnmatch.fnmatchcase(part.casefold().rstrip(" ."), x) for part in path.split("/") for x in PRIVATE)


def version(text):
    return tomllib.loads(text)["project"]["version"]


def last_release(head):
    """The commit that set the current version, or the one before it if that is the newest. None: there is none."""
    release = git_maybe("log", "-1", "--format=%H", "-G^version *=", head, "--", "pyproject.toml")
    return git_maybe("rev-parse", "-q", "--verify", f"{head}^") if release == head else release or None


def fork_point(base):
    """The commit to compare with. base is what the caller named: None for nothing, "" or zeros for a new branch.
    None as the answer means there is nothing to compare with, so everything is new."""
    head = git("rev-parse", "HEAD").strip()
    if base and base.strip("0"):
        commit = git_maybe("rev-parse", "-q", "--verify", f"{base}^{{commit}}")
        if commit and commit != head:
            fork = git_maybe("merge-base", commit, head)
            if fork:
                return commit if fork == head else fork  # equal: HEAD was moved back
        elif not commit and not re.fullmatch("[0-9a-f]{40}", base):
            sys.exit(f"unknown commit or branch: {base}")
    if git("rev-parse", "--is-shallow-repository").strip() == "true":
        sys.exit("this clone has only part of the history, so what changed is unknown; run: git fetch --unshallow")
    on_main = git_maybe("symbolic-ref", "--short", "-q", "HEAD") in (None, "main")
    for ref in ["origin/main"] if on_main else ["main", "origin/main"]:
        if fork := git_maybe("merge-base", ref, head):
            if fork == head and base is not None:  # named a base that says nothing: look further back
                break
            return fork
    return last_release(head)


def changed(base=None):
    """The features to check, and whether that is everything."""
    fork = fork_point(base)
    old, before = {}, None
    if fork:
        if text := git_maybe("show", f"{fork}:features.toml"):
            old = tomllib.loads(text)["features"]
        if text := git_maybe("show", f"{fork}:pyproject.toml"):
            before = version(text)
    if before is None or before != version((ROOT / "pyproject.toml").read_text()):
        return set(FEATURES), True
    print(f"comparing with {fork[:12]}")
    # --no-renames lists both ends of a move. The second diff catches what was committed and then undone on disk.
    touched = {*paths("diff", "--name-only", "--no-renames", fork), *paths("diff", "--name-only", "--no-renames", fork, "HEAD"),
               *paths("ls-files", "--others", "--exclude-standard")}
    names = {n for n, f in FEATURES.items() if n in old and old[n]["files"] != f["files"]}
    for p in touched:
        found = owners(p, FEATURES) | owners(p, old)
        names |= found & set(FEATURES)
        # documents and proofs change no test, except the invented company that the tests are built on
        if not found and not p.endswith(".md") and (not p.startswith("proofs/") or p in ("proofs/company.py", "proofs/__init__.py")):
            names.add("core")
    return names, False


def check_files():
    listed = [p for p in paths("ls-files", "--cached", "--others", "--exclude-standard") if (ROOT / p).exists()]
    if found := [p for p in paths("ls-files") if private(p)]:
        sys.exit(f"these files must not be published: {found}")
    if found := sorted({p for p in paths("log", "-m", "--no-renames", "--format=", "--name-only", "HEAD") if private(p)}):
        sys.exit(f"these files must not be published, and are still in the history: {found}")
    if stray := [p for p in listed if p.startswith(("backbone/", "tests/")) and not owners(p, FEATURES)]:
        sys.exit(f"these files belong to no feature in features.toml: {stray}")
    named = [x for f in FEATURES.values() for x in f["files"]]
    if gone := [x for x in named if not any(p == x or (x.endswith("/") and p.startswith(x)) for p in listed)]:
        sys.exit(f"features.toml names files that do not exist: {gone}")


def pytest(deadline, *args, **kw):
    try:
        return subprocess.run([sys.executable, "-m", "pytest", "-q", *args], cwd=ROOT, timeout=deadline - time.monotonic(), **kw)
    except subprocess.TimeoutExpired:
        sys.exit("FAILED: over the time limit")


def require_tests(deadline, names, *select):
    """Stop unless every one of these features has a test to run."""
    if not names:
        return
    where = [f"tests/{n}" for n in sorted(names) if (ROOT / "tests" / n).is_dir()]
    out = pytest(deadline, "--collect-only", *select, *where, capture_output=True, text=True) if where else None
    if out and out.returncode not in (0, 5):  # 5: nothing to collect
        sys.exit(out.stdout + out.stderr)
    have = {line.split("/")[1] for line in out.stdout.splitlines() if "::" in line} if out else set()
    if missing := sorted(set(names) - have):
        sys.exit(f"no {'contract ' if select else ''}tests for: {missing}")


def main(args):
    everything = "--all" in args
    if everything:
        names = set(FEATURES)
    elif "--changed" in args:
        rest = [a for a in args if a != "--changed"]
        names, everything = changed(rest[0] if rest else None)
    else:
        names = set(args)
        if unknown := names - set(FEATURES):
            sys.exit(f"unknown features: {sorted(unknown)}; known: {sorted(FEATURES)}")

    check_files()
    if subprocess.run([sys.executable, "-m", "ruff", "check", "-q", "."], cwd=ROOT).returncode:
        return 1
    if not names:
        print("no feature changed; style check only")
        return 0

    contracts = not everything and any(FEATURES[n].get("contracts") for n in names)
    if contracts:
        names.add("core")  # core has no contract tests: its tests are short, so all of them run
    others = sorted(set(FEATURES) - names) if contracts else []
    limit = LIMITS["everything_seconds"]
    if not everything:
        limit = min(limit, LIMITS["feature_seconds"] * len(names))
    start = time.monotonic()
    deadline = start + limit
    require_tests(deadline, names)
    # everything includes the check that no feature lost its contract tests
    require_tests(deadline, set(FEATURES) - {"core"} if everything else others, "-m", "contract")
    for where, select in ((sorted(names), []), (others, ["-m", "contract"])):
        if not where:
            continue
        code = pytest(deadline, "-n", "4", "--dist", "loadfile", "--durations=3", *select, *(f"tests/{n}" for n in where)).returncode
        if code:
            return code
    also = f" and the contracts of {', '.join(others)}" if others else ""
    print(f"checked {', '.join(sorted(names))}{also} in {time.monotonic() - start:.1f} s (limit {limit} s)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
