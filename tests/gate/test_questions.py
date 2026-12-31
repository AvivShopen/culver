"""The sets of questions for claims 14 and 15. Each is worth something only once, so no question may come back and no
file may hold the answers to two sets. Whoever works on the product should not get to know the newest set."""
import csv
import json
import re
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pytest

from proofs import p9_public_questions as public_set
from proofs import p14_speed as speed
from proofs import p15_accuracy as accuracy
from proofs.gate_questions import check
from proofs.live import admin
from proofs.questions import easy, thirty, twenty

SETS = speed.QUESTION_SETS
NEWEST = SETS[max(SETS)]


def words(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def asked(questions):
    return {words(w) for f in questions.FACTS for w in f.wordings}


def test_every_answer_is_found_twice(company):
    with admin() as db:
        for questions in SETS.values():
            check(db, questions)


def test_a_wrong_answer_is_noticed_but_not_named(company):
    fact = NEWEST.FACTS[0]
    changed = SimpleNamespace(FACTS=[replace(fact, answer={"x": 1}), *NEWEST.FACTS[1:]], by_query=NEWEST.by_query, by_hand=NEWEST.by_hand, __name__="x")
    with admin() as db, pytest.raises(SystemExit, match="1 answers do not fit") as stop:
        check(db, changed)
    assert fact.id not in str(stop.value)  # whoever starts a run should not get to know the questions


def test_no_company_question_comes_back(company):
    with admin() as db:
        older, ids = {words(case[-3]) for case in (*twenty(db), *easy(db), *thirty(db))}, set()
    for number, questions in SETS.items():
        new = asked(questions)
        how_many, again = len(new), new & older  # worked out first: a failed assert prints all it was given, and nobody should see the new ones
        assert how_many == 60 and not again, f"set {number}"
        repeated = ids & {f.id for f in questions.FACTS}
        assert not repeated, f"set {number}"
        older, ids = older | new, ids | {f.id for f in questions.FACTS}


def test_the_sets_have_the_same_mix():
    first, *later = (Counter((f.who, f.needs, f.answer is None, len(f.wordings)) for f in questions.FACTS) for questions in SETS.values())
    assert later == [first] * (len(SETS) - 1)


@pytest.mark.parametrize("size, last", [("the real file", 30), (210, 30), (250, 60)])
def test_no_public_question_is_drawn_twice(size, last, monkeypatch, tmp_path):
    if isinstance(size, int):
        monkeypatch.setattr(public_set, "QUESTIONS", tmp_path / "questions.csv")
        with open(public_set.QUESTIONS, "w", newline="") as f:
            csv.writer(f).writerows([("db_name", "question"), *((f"db{i % 7}", f"question {i}") for i in range(size))])
    elif not public_set.QUESTIONS.exists():
        pytest.skip("the public set is not in the cache folder")
    draws = {n: accuracy.draw(n) for n in SETS}
    everything = [*public_set.draw(), *(c for cases in draws.values() for c in cases)]
    how_many, different = len(everything), len({(c["db_name"], words(c["question"])) for c in everything})
    assert how_many == different and [len(cases) for cases in draws.values()] == [60, 60, last]
    if last == 30:  # as it really is: the public part has the same weight in every set
        assert {len(cases) * accuracy.PUBLIC_ROUNDS[n] for n, cases in draws.items()} == {180}


def open_set(*args):
    return speed.open_run(speed.arguments("x").parse_args(["--through", "command", "--stop-at-usd", "1", *args]))


def test_two_sets_never_share_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(speed, "OUT", tmp_path)
    runs = {n: open_set("--questions", str(n)) for n in SETS}
    for n, run in runs.items():
        assert f"questions_{n}" in run.path.name and f"question set {n}" in str(run)
        for other in set(SETS) - {n}:
            with pytest.raises(SystemExit, match="Name another file"):
                open_set("--questions", str(other), "--run", str(run.path))
    assert open_set().path == runs[3].path
    older = tmp_path / "older.jsonl"  # from before there was more than one set
    older.write_text(json.dumps({k: v for k, v in runs[1].about.items() if k != "questions"}) + "\n")
    with pytest.raises(SystemExit, match="Name another file"):
        open_set("--run", str(older))


def test_nothing_is_proven_with_questions_that_are_used_up(monkeypatch, tmp_path):
    monkeypatch.setattr(speed, "OUT", tmp_path)
    monkeypatch.setattr(speed, "marks", lambda *a: [])
    monkeypatch.setattr(accuracy, "marks", lambda *a: [])
    run = open_set()
    run.about["connection"] = speed.CONNECTIONS["service"]
    one = {"status": "answered", "right": True, "cost": 0, "output": {}, "reference_is_empty": False, "seconds": 1, "own_seconds": 0, "sources": 1,
           "calls": [{"kind": "next", "seconds": 1, "command": None}], "under_way": 20}
    asked_in = lambda part, rounds, size: [{**one, "part": part, "round": n, "id": str(i), "fact": i // 2} for n in range(1, rounds + 1) for i in range(size)]
    run.results = asked_in("company", 5, 60) + asked_in("load", 5, 60) + asked_in("public", 6, 30) + asked_in("saved", 1, 1000)
    for used_up in (True, False):
        monkeypatch.setattr(speed, "USED_UP", {run.about["questions"]} if used_up else set())
        for passed, text, _ in (speed.result(run), accuracy.result(run, 30)):
            assert passed is not used_up and ("used up" in text) is used_up


def test_fewer_public_questions_are_asked_more_often_and_said(monkeypatch, tmp_path):
    monkeypatch.setattr(speed, "OUT", tmp_path)
    monkeypatch.setattr(speed, "USED_UP", set())
    done = {"status": "answered", "right": True, "cost": 0, "output": {}, "reference_is_empty": False}
    asked_in = lambda part, rounds, size: [{**done, "part": part, "round": n, "id": str(i), "fact": i // 2} for n in range(1, rounds + 1) for i in range(size)]
    run = open_set()
    run.results = asked_in("company", 5, 60) + asked_in("public", 6, 30)
    passed, text, details = accuracy.result(run, 30)
    assert passed and "only 30 public questions were left to draw, asked in 6 rounds" in text
    assert details["run"]["questions"] == 3 and len(details["public"]["rounds"]) == 6
    run.results = asked_in("company", 5, 60) + asked_in("public", 3, 30)
    passed, text, _ = accuracy.result(run, 30)
    assert not passed and "missing {'public': 90}" in text
