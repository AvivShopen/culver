"""What the channels rely on in the core: the request they build and the result they pass on."""
import pytest

from backbone.channels import cli, make_app
from backbone.channels.server import answer
from backbone.core import Caller, Core
from backbone.models import Scripted
from backbone.permissions import Everyone
from tests.contracts import contract

ANA = Caller("ana", {"region": "north"})


def core():
    return Core(Scripted([{"action": "answer", "output": "hi", "evidence": ["r1"]}]), [], Everyone(), ["Be brief."])


@contract
def test_the_reply_has_the_answer_and_its_evidence_but_not_who_asked():
    status, reply = answer(core(), ANA, {"question": "q"})
    assert status == 200 and (reply["status"], reply["output"]) == ("answered", "hi")
    assert reply["evidence"][0]["ref"] == "rule" and "reason" in reply
    assert "caller" not in reply and "steps" not in reply


@contract
def test_a_lowered_limit_reaches_the_core():
    reply = answer(core(), ANA, {"question": "q", "limits": {"steps": 0}})[1]
    assert reply["status"] == "limit" and reply["reason"]


@contract
@pytest.mark.parametrize("args", [[], ["--json"]])
def test_the_command_line_shows_the_reply(serve, monkeypatch, capsys, args):
    monkeypatch.setenv("BACKBONE_KEY", "key-1")
    with serve(make_app(core(), {"key-1": ANA})) as url:
        assert cli.main(["--url", url, *args, "q"]) == 0
    out = capsys.readouterr().out
    assert "hi" in out and "rule" in out and "north" not in out
