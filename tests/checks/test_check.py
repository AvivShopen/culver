"""scripts/check.py decides what gets tested, so it is tried here on small throwaway repositories."""
import importlib.util
import pathlib
import subprocess
import sys

import pytest

from tests.contracts import contract

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "check.py"
CONFIG = """[limits]
feature_seconds = 60
everything_seconds = 300
[features.core]
files = ["backbone/core.py"]
contracts = true
[features.one]
files = ["backbone/one.py"]
[features.two]
files = ["backbone/two.py"]
[features.checks]
files = ["scripts/check.py"]
contracts = true
"""
PROJECT = '[project]\nname = "x"\nversion = "1"\ndependencies = []\n'
ALL = {"core", "one", "two", "checks"}
TEST = "import pytest\n\n\n@pytest.mark.contract\ndef test_it():\n    pass\n"


class Repo:
    def __init__(self, root):
        self.root = root
        self.git("init", "-q", "-b", "main")
        self.write("features.toml", CONFIG)
        self.write("pyproject.toml", PROJECT + '[tool.pytest.ini_options]\nmarkers = ["contract"]\n[tool.ruff.lint]\nselect = ["E9"]\n')
        self.write("scripts/check.py", SCRIPT.read_text())
        self.write(".gitignore", "__pycache__/\n.*_cache/\n")
        for name in ALL:
            if name != "checks":
                self.write(f"backbone/{name}.py", f"# {name}\n")
            self.write(f"tests/{name}/test_{name}.py", TEST)
        self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                              cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, text="x = 1\n"):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def commit(self):
        self.git("add", "-A", "-f", ".", ":!*__pycache__*", ":!*_cache*")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def load(self):
        spec = importlib.util.spec_from_file_location("check_under_test", self.root / "scripts/check.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def changed(self, base=None):
        return self.load().changed(base)[0]

    def run(self, *args):
        p = subprocess.run([sys.executable, "scripts/check.py", *args], cwd=self.root, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("GIT_DIR", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    (tmp_path / "repo").mkdir()
    return Repo(tmp_path / "repo")


@contract
def test_a_branch_checks_what_it_changed(repo):
    repo.git("checkout", "-q", "-b", "work")
    assert repo.changed() == set()
    repo.write("backbone/one.py")
    assert repo.changed() == {"one"}
    repo.commit()
    repo.write("backbone/two.py")  # not committed yet
    assert repo.changed() == {"one", "two"}


def test_commits_made_on_main_are_compared_with_what_was_there(repo):
    repo.write("backbone/one.py")
    first = repo.commit()
    repo.write("backbone/two.py")
    repo.commit()
    assert repo.changed() == repo.changed("main") == {"one", "two"}  # no origin: everything since this version was set
    repo.git("update-ref", "refs/remotes/origin/main", first)
    assert repo.changed() == {"two"}


@pytest.mark.parametrize("base", ["", "0" * 40, "1234567890" * 4])  # a new branch, or a commit that is gone
def test_a_base_that_cannot_be_used(repo, base):
    repo.git("checkout", "-q", "-b", "work")
    repo.write("backbone/one.py")
    repo.commit()
    assert repo.changed(base) == {"one"}
    repo.git("checkout", "-q", "main")
    assert repo.changed(base) == ALL


def test_a_mistyped_base_and_a_shallow_clone_fail(repo, tmp_path):
    with pytest.raises(SystemExit, match="unknown commit"):
        repo.changed("mian")
    repo.write("backbone/one.py")
    repo.commit()
    subprocess.run(["git", "clone", "-q", "--depth", "1", repo.root.as_uri(), str(tmp_path / "shallow")], check=True)
    repo.root = tmp_path / "shallow"
    with pytest.raises(SystemExit, match="part of the history"):
        repo.changed("0" * 40)


def test_moving_history_backwards_is_a_change(repo):
    old = repo.git("rev-parse", "HEAD")
    repo.write("backbone/one.py")
    later = repo.commit()
    repo.git("reset", "-q", "--hard", old)
    assert repo.changed(later) == {"one"}


def test_both_ends_of_a_move_and_every_deletion_count(repo):
    repo.git("checkout", "-q", "-b", "work")
    repo.git("mv", "backbone/one.py", "backbone/moved.py")
    repo.write("features.toml", CONFIG.replace('"backbone/two.py"', '"backbone/two.py", "backbone/moved.py"')
               .replace('"backbone/one.py"', '"backbone/none.py"'))
    assert {"one", "two"} <= repo.changed()
    repo.git("reset", "-q", "--hard")
    (repo.root / "backbone/two.py").unlink()
    assert repo.changed() == {"two"}


def test_a_change_undone_on_disk_but_committed_counts(repo):
    repo.git("checkout", "-q", "-b", "work")
    repo.write("backbone/one.py")
    repo.commit()
    repo.write("backbone/one.py", "# one\n")
    assert repo.changed() == {"one"}


@pytest.mark.parametrize("path", ["pyproject.toml", "features.toml", "scripts/other.py", ".github/workflows/x.yml", "proofs/company.py"])
def test_files_of_no_feature_that_tests_depend_on(repo, path):
    repo.git("checkout", "-q", "-b", "work")
    old = (repo.root / path).read_text() if (repo.root / path).exists() else ""
    repo.write(path, old + "\n# changed\n")
    assert repo.changed() == {"core"}


def test_documents_change_nothing_and_a_new_version_changes_everything(repo):
    repo.git("checkout", "-q", "-b", "work")
    repo.write("README.md")
    repo.write("proofs/results/r.txt")
    assert repo.changed() == set()
    repo.write("pyproject.toml", PROJECT.replace('"1"', '"2"'))
    assert repo.changed() == ALL


def test_names_with_accents_and_spaces(repo):
    repo.write("features.toml", CONFIG.replace('"backbone/one.py"', '"backbone/one.py", "backbone/sub/"'))
    repo.write("backbone/sub/a.py")
    repo.commit()
    repo.git("checkout", "-q", "-b", "work")
    repo.write("backbone/sub/é t.txt")
    assert repo.changed() == {"one"}
    repo.write("notes é/CLAUDE.md")
    repo.commit()
    code, out = repo.run("one")
    assert code == 1 and "must not be published" in out


@pytest.mark.parametrize("path", ["docs/Claude.MD", "a/.claude/settings.json", ".CURSOR/rules", "x/.Env.local", "agents.md ", "k/Server.PEM"])
def test_private_files_in_unusual_places(repo, path):
    assert repo.load().private(path)


def test_a_private_file_stays_refused_while_it_is_in_the_history(repo):
    repo.write("CLAUDE.md")
    repo.commit()
    repo.git("rm", "-q", "CLAUDE.md")
    repo.commit()
    code, out = repo.run("one")
    assert code == 1 and "still in the history" in out


def test_a_feature_whose_files_are_gone_fails(repo):
    (repo.root / "backbone/two.py").unlink()
    code, out = repo.run("one")
    assert code == 1 and "do not exist: ['backbone/two.py']" in out


@pytest.mark.parametrize(("text", "args", "complaint"), [
    ("", ["one"], "no tests for: ['one']"),
    ("def test_it():\n    pass\n", ["core"], "no contract tests for: ['one']"),
])
def test_a_feature_with_no_tests_left_fails(repo, text, args, complaint):
    repo.write("tests/one/test_one.py", text)
    code, out = repo.run(*args)
    assert code == 1 and complaint in out


def test_a_whole_run(repo):
    repo.write("tests/two/test_two.py", TEST + "\n\ndef test_not_a_contract():\n    raise AssertionError\n")
    repo.commit()
    repo.git("checkout", "-q", "-b", "work")
    repo.write("backbone/core.py")
    code, out = repo.run("--changed")
    assert code == 0, out  # of two, which did not change, only the contract test ran
    assert "checked core and the contracts of checks, one, two" in out
