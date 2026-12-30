import json
import os
import subprocess
import sys

import pytest

from backbone.channels import cli, make_app
from backbone.core import Caller, Core
from backbone.models import Scripted
from backbone.permissions import Everyone


def reply(calls, system, transcript):
    if "no" in transcript.split("\n")[1]:
        return {"action": "refuse", "reason": "not in the sources"}
    if "total" in transcript:
        return {"action": "answer", "output": {"total": 3}, "evidence": ["r1"]}
    return {"action": "answer", "output": "Grün \x1b[31m<script>\x9b", "evidence": ["r1"]}


@pytest.fixture(scope="module")
def url(serve):
    with serve(make_app(Core(Scripted(reply), [], Everyone(), ["Be brief."]), {"key-1": Caller("ana")})) as u:
        yield u


@pytest.fixture
def run(url, monkeypatch, capsys):
    monkeypatch.setenv("BACKBONE_KEY", "key-1")

    def run(*args):
        code = cli.main(["--url", url, *args])
        return code, *capsys.readouterr()

    return run


def test_plain_text_cannot_control_the_terminal(run):
    code, out, _ = run("colour?")
    assert code == 0 and out == "Grün [31m<script>\n\nEvidence: rule: Be brief.\n"


def test_json_is_the_whole_reply(run):
    code, out, _ = run("--json", "colour?")
    assert code == 0 and out.isascii()
    assert json.loads(out)["output"] == "Grün \x1b[31m<script>\x9b"


def test_form(run, tmp_path):
    (tmp_path / "f.json").write_text('{"type": "object", "required": ["total"]}')
    code, out, _ = run("--form", str(tmp_path / "f.json"), "--json", "total?")
    assert code == 0 and json.loads(out)["output"] == {"total": 3}


def test_no_answer(run):
    code, out, err = run("no?")
    assert (code, out, err) == (1, "", "refused: not in the sources\n")


def test_lowered_limit(run):
    code, _, err = run("--limit", "steps=0", "colour?")
    assert code == 1 and err == "limit: stopped after 0 steps\n"


def test_unknown_key(run, monkeypatch):
    monkeypatch.setenv("BACKBONE_KEY", "wrong")
    assert run("q")[::2] == (1, "refused: unknown access key\n")


@pytest.mark.parametrize("key", [None, ""])
def test_key_is_required(run, monkeypatch, key):
    monkeypatch.delenv("BACKBONE_KEY")
    if key is not None:
        monkeypatch.setenv("BACKBONE_KEY", key)
    with pytest.raises(SystemExit) as stop:
        run("q")
    assert stop.value.code == 2


@pytest.mark.parametrize("args", [["--form", "/does/not/exist"], ["--url", "http://127.0.0.1:1"]])
def test_server_cannot_be_asked(run, args):
    code, out, err = run(*args, "q")
    assert code == 2 and not out and err.startswith("error: ")


def test_as_a_program(url):
    env = {**os.environ, "BACKBONE_KEY": "key-1", "BACKBONE_URL": url}
    p = subprocess.run([sys.executable, "-m", "backbone.channels.cli", "--json", "colour?"], env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and json.loads(p.stdout)["status"] == "answered" and not p.stderr


@pytest.mark.parametrize("value", ["steps", "steps=many", 'steps="3"', "colour=3"])
def test_a_wrong_limit_is_a_usage_error(run, value):
    with pytest.raises(SystemExit) as stop:
        run("--limit", value, "q")
    assert stop.value.code == 2
