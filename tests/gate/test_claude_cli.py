"""The adapter that the proofs use for Claude, against a stand-in for the command."""
import json
import os

import pytest

from proofs.claude_cli import ClaudeCLI
from tests.contracts import model_contract


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    def install(reply):
        f = tmp_path / "claude"
        f.write_text(f"#!/bin/sh\ncat > /dev/null\necho '{json.dumps(reply)}'\n")
        f.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    return install


def test_claude_cli(fake_claude):
    fake_claude({"structured_output": {"action": "refuse"}, "total_cost_usd": 0.01})
    model_contract(ClaudeCLI())


def test_a_claude_error_is_raised(fake_claude):
    fake_claude({"is_error": True, "result": "limit reached"})
    with pytest.raises(RuntimeError, match="limit reached"):
        ClaudeCLI().next("s", "t", {})
