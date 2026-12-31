"""The first thing a newcomer runs. It must start, and its two people must see different things."""
import importlib.util
from pathlib import Path

import pytest

from culver.core import Request
from culver.models import Scripted
from tests.contracts import contract

spec = importlib.util.spec_from_file_location("try_it", Path(__file__).parents[2] / "examples" / "try_it.py")
try_it = importlib.util.module_from_spec(spec)
spec.loader.exec_module(try_it)


@contract
@pytest.mark.parametrize("key, sees", [("owner", True), ("barista", False)])
def test_only_the_owner_sees_the_wages(key, sees):
    seen = []

    def reply(n, system, transcript):
        seen.append(system + transcript)
        return {"action": "fetch", "fetches": [{"source": "documents", "input": "wages barista earns"}]}

    core, keys, _ = try_it.cafe(Scripted(reply))
    core.handle(Request(keys[key], "What does a new barista earn?"))
    assert ("14.20" in "".join(seen)) is sees
    assert ("Wages" in "".join(seen)) is sees  # not even that such a text exists


def test_a_folder_is_read_in_pieces(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "long.md").write_text("\n\n".join(f"Paragraph {n}. " + "word " * 100 for n in range(20)))
    (tmp_path / "short.txt").write_text("Only this.")
    (tmp_path / "empty.md").write_text(" \n\n ")
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "secret.md").write_text("not for you")
    docs = try_it.read_folder(tmp_path)
    assert {d["title"] for d in docs} == {"long", "short"}
    assert len({d["id"] for d in docs}) == len(docs) > 2
    assert all(len(d["text"]) <= try_it.LONGEST for d in docs)
    assert all(sum(f"Paragraph {n}." in d["text"] for d in docs) == 1 for n in range(20))


def test_nothing_is_lost_from_one_endless_paragraph():
    text = "x" * (try_it.LONGEST * 2 + 5)
    assert "".join(try_it.pieces(text)) == text


def test_an_empty_folder_says_so(tmp_path):
    with pytest.raises(SystemExit, match="no .md or .txt files"):
        try_it.own_folder(None, tmp_path)
