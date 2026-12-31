"""Culver inside an app, and the example shop that shows it."""
import difflib
import importlib
import sys
import threading
import time
from datetime import date
from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, field_validator
from starlette.testclient import TestClient

import culver.app
from culver import Caller, Culver, Documents, Tables
from culver.models import Scripted
from tests.contracts import contract

SHOP = Path(__file__).parents[2] / "examples" / "shop"
SALES = {"sales": (["shop", "euros"], [("north", 1), ("south", 2)])}


class Decision(BaseModel):
    decision: Literal["yes", "no"]
    reason: str


def looks_then(sql, output, source="tables"):
    return Scripted(lambda calls, system, transcript: {"action": "fetch", "source": source, "input": sql} if calls % 2 else
                    {"action": "answer", "output": output, "evidence": ["e1"]})


@contract
@pytest.mark.parametrize("claims, seen", [({}, 0), ({"shop": "north"}, 1), ({"shop": ["north", "south"]}, 3)])
def test_rows_of_others_stay_hidden_unless_the_app_says_otherwise(claims, seen):
    culver = Culver(Tables(SALES, own_rows=("shop", "shop")), model=looks_then("select coalesce(sum(euros), 0) as s from sales", "ok"))
    answer = culver.ask("How much?", Caller("ben", claims))
    assert answer.status == "answered" and [i["rows"] for i in answer.steps[0]["items"]] == [[{"s": seen}]]


def test_a_form_can_be_a_pydantic_model():
    ask = lambda output: Culver(Tables(SALES), model=looks_then("select 1 as x", output)).ask("Is it?", form=Decision)
    assert ask({"decision": "yes", "reason": "It is."}).output == Decision(decision="yes", reason="It is.")
    wrong = ask({"decision": "maybe", "reason": "Who knows."})
    assert wrong.status == "invalid" and not isinstance(wrong.output, Decision)


class Day(BaseModel):
    model_config = ConfigDict(strict=True)
    day: date

    @field_validator("day")
    @classmethod
    def not_long_ago(cls, value):
        if value.year < 2000:
            raise ValueError("that is long ago")
        return value


@pytest.mark.parametrize("days, status, output", [(["1999-01-01", "2026-01-02"], "answered", Day(day=date(2026, 1, 2))),
                                                  (["1999-01-01"], "invalid", None)])
def test_what_a_validator_refuses_can_be_corrected(days, status, output):
    left = list(days)
    answer = lambda: {"action": "answer", "output": {"day": left.pop(0) if len(left) > 1 else left[0]}, "evidence": ["e1"]}
    model = Scripted(lambda calls, *_: {"action": "fetch", "source": "tables", "input": "select 1 as x"} if calls == 1 else answer())
    result = Culver(Tables(SALES), model=model).ask("When?", form=Day)
    assert (result.status, result.output) == (status, output) and ("long ago" in result.reason) == (status == "invalid")


def test_a_mistake_is_named_at_the_start():
    with pytest.raises(ValueError, match="same name"):
        Culver(Tables(SALES), Tables(SALES), model=Scripted([]))
    with pytest.raises(ValueError, match="list of texts"):
        Culver(Tables(SALES), model=Scripted([]), rules="Be kind.")


@contract
def test_no_permissions_are_not_all_permissions():
    from culver.permissions import RuleFile
    model = Scripted([{"action": "fetch", "source": "tables", "input": "select * from sales"}, {"action": "refuse", "reason": "no"}])
    assert "north" not in str(Culver(Tables(SALES), model=model, permissions=RuleFile([])).ask("How much?").steps)


def test_what_happened_can_be_kept():
    class Store:
        run_id, steps, spent, seconds, kept = "run-1", [], 0.0, 0.0, []

        def open(self, run_id, request):
            return self

        def spend(self, dollars, seconds, settle=False):
            return dollars

        def add(self, n, step, seconds):
            self.kept.append(step)

        def forget_after(self, n): pass

        def close(self, result):
            self.kept.append(result.output)

    answer = Culver(Tables(SALES), model=looks_then("select 1 as x", "ok"), store=Store()).ask("Is it?")
    assert answer.run_id == "run-1" and Store.kept[0]["source"] == "tables" and Store.kept[-1] == "ok"


def test_documents_can_be_a_folder(tmp_path):
    (tmp_path / "rules.md").write_text("# Rules\n\nNo dogs.")
    assert [d["title"] for d in Documents(tmp_path).docs] == ["Rules"] == [d["title"] for d in Documents(str(tmp_path)).docs]
    with pytest.raises(ValueError, match="no texts"):
        Documents(tmp_path / "nothing")


# --- the shop ---

@pytest.fixture
def shop(tmp_path, monkeypatch):
    """Start before.py or after.py with a database of its own and a model that follows a script."""
    monkeypatch.syspath_prepend(SHOP)

    def start(name, model=None):
        for module in ("data", "before", "after"):
            sys.modules.pop(module, None)
        monkeypatch.setattr(importlib.import_module("data"), "FILE", tmp_path / "shop.db")
        monkeypatch.setattr(culver.app, "make_model", lambda settings: model)
        return TestClient(importlib.import_module(name).app)

    yield start
    for module in ("data", "before", "after"):
        sys.modules.pop(module, None)


def decisions(page):
    return [r["decision"] for r in page.get("/refunds").json()["requests"]]


def wait_for(page, wanted):
    end = time.monotonic() + 20
    while decisions(page) != wanted and time.monotonic() < end:
        time.sleep(.05)
    assert decisions(page) == wanted


def test_before_somebody_decides_every_request(shop):
    page = shop("before")
    assert "Refund requests" in page.get("/").text and decisions(page) == [None] * 8
    page.post("/refunds/1", json={"decision": "refund"})
    page.post("/pay")
    page.post("/refunds/1", json={"decision": "decline"})  # it has been paid by now
    page.post("/refunds", json={"order_id": 1009, "message": "The glass is broken."})
    assert decisions(page) == ["refund", *[None] * 8]


def test_after_every_request_is_decided_as_it_comes_in(shop):
    def model(system, transcript, schema):
        looked = "e1" in transcript.split("FETCHED")[-1] or "select" in transcript
        return ({"action": "answer", "output": {"decision": "refund", "reason": "Rule 1."}, "evidence": ["e1"]} if looked else
                {"action": "fetch", "source": "database", "input": "select * from refund_requests"}), 0.0

    page = shop("after", type("Model", (), {"next": staticmethod(model)})())
    wait_for(page, ["refund"] * 8)
    page.post("/refunds", json={"order_id": 1009, "message": "The glass is broken."})
    wait_for(page, ["refund"] * 9)
    page.post("/refunds/1", json={"decision": "decline"})  # a person has the last word
    assert decisions(page)[0] == "decline"


def test_a_person_who_was_faster_has_the_last_word(shop):
    go = threading.Event()

    def model(system, transcript, schema):
        go.wait(20)
        return ({"action": "answer", "output": {"decision": "refund", "reason": "Rule 1."}, "evidence": ["e1"]}
                if "select" in transcript else {"action": "fetch", "source": "database", "input": "select 1 as x"}), 0.0

    page = shop("after", type("Model", (), {"next": staticmethod(model)})())
    page.post("/refunds/1", json={"decision": "decline"})
    go.set()
    wait_for(page, ["decline", *["refund"] * 7])


def test_if_culver_cannot_decide_a_person_has_to(shop):
    page = shop("after", Scripted([{"action": "refuse", "reason": "I do not know."}]))
    time.sleep(1)
    assert decisions(page) == [None] * 8


def test_nothing_of_the_shop_had_to_change():
    """The whole point of the example. Only the line that takes a request in now also hands it to Culver."""
    before, after = ((SHOP / f"{name}.py").read_text().split('"""', 2)[2].splitlines() for name in ("before", "after"))
    lost = [line[2:].strip() for line in difflib.ndiff(before, after) if line.startswith("- ")]
    assert lost == ['data.add(sent["order_id"], sent["message"])']
