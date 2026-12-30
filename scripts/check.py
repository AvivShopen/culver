"""Run the checks a change needs, and no more.

  check.py postgres models     these features
  check.py --changed [BASE]    features changed since BASE (default: main); everything if the version changed
  check.py --all               everything; meant for version changes

Fails when a test fails, when a time limit in features.toml is passed, when a file belongs to no feature,
or when a file that should stay private is tracked by git.
"""
import fnmatch
import pathlib
import subprocess
import sys
import time
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = tomllib.loads((ROOT / "features.toml").read_text())
FEATURES, LIMITS = CONFIG["features"], CONFIG["limits"]
PRIVATE = ["CLAUDE*.md", "AGENTS.md", "GEMINI.md", ".claude/*", ".cursor/*", ".cursorrules", ".mcp.json", ".env", "*.pem"]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def owner(path):
    for name, f in FEATURES.items():
        if path.startswith(f"tests/{name}/") or any(path == x or (x.endswith("/") and path.startswith(x)) for x in f["files"]):
            return name


def version(text):
    return tomllib.loads(text)["project"]["version"]


def changed(base):
    fork = git("merge-base", base, "HEAD").strip()
    paths = set(git("diff", "--name-only", fork).split()) | set(git("ls-files", "--others", "--exclude-standard").split())
    if "pyproject.toml" in paths:
        try:
            before = version(git("show", f"{fork}:pyproject.toml"))
        except subprocess.CalledProcessError:
            before = None
        if before != version((ROOT / "pyproject.toml").read_text()):
            return set(FEATURES), True
    return {o for p in paths if (o := owner(p))}, False


def main(args):
    everything = "--all" in args
    if everything:
        names = set(FEATURES)
    elif "--changed" in args:
        rest = [a for a in args if a != "--changed"]
        names, everything = changed(rest[0] if rest else "main")
    else:
        names = set(args)
        if unknown := names - set(FEATURES):
            sys.exit(f"unknown features: {sorted(unknown)}; known: {sorted(FEATURES)}")

    tracked = git("ls-files", "--cached", "--others", "--exclude-standard").split()
    names_of = lambda p: (p, p.split("/")[-1])
    if private := [p for p in git("ls-files").split() if any(fnmatch.fnmatch(n, x) for n in names_of(p) for x in PRIVATE)]:
        sys.exit(f"these files must not be published: {private}")
    if stray := [p for p in tracked if p.startswith(("backbone/", "tests/")) and not owner(p)]:
        sys.exit(f"these files belong to no feature in features.toml: {stray}")

    py = sys.executable
    if subprocess.run([py, "-m", "ruff", "check", "-q", "."], cwd=ROOT).returncode:
        return 1
    if not names:
        print("no feature changed; style check only")
        return 0
    paths = [f"tests/{n}" for n in sorted(names) if (ROOT / "tests" / n).exists()]
    if missing := sorted(n for n in names if f"tests/{n}" not in paths):
        sys.exit(f"no tests for: {missing}")
    runs = [(paths, [])]
    if not everything and any(FEATURES[n].get("contracts") for n in names):
        runs.append(([f"tests/{n}" for n in FEATURES if n not in names and (ROOT / "tests" / n).exists()], ["-m", "contract"]))
    limit = LIMITS["everything_seconds"] if everything else LIMITS["feature_seconds"] * len(names)
    start = time.monotonic()
    for where, extra in runs:
        if not where:
            continue
        try:
            code = subprocess.run([py, "-m", "pytest", "-q", "-n", "4", "--dist", "loadfile", "--durations=3", *extra, *where],
                                  cwd=ROOT, timeout=limit - (time.monotonic() - start)).returncode
        except subprocess.TimeoutExpired:
            sys.exit(f"FAILED: over the time limit of {limit} s")
        if code not in (0, 5):  # 5: this selection has no tests
            return code
    print(f"checked {', '.join(sorted(names))} in {time.monotonic() - start:.1f} s (limit {limit} s)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
