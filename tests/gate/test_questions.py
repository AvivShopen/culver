"""The sets of questions for claims 14 and 15. Each is worth something only once, so no question may come back and no
file may hold the answers to two sets."""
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

FIRST, SECOND = speed.QUESTION_SETS[1], speed.QUESTION_SETS[2]


def words(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def asked(questions):
    return {words(w) for f in questions.FACTS for w in f.wordings}


def test_every_answer_is_found_twice(company):
    with admin() as db:
        for questions in speed.QUESTION_SETS.values():
            check(db, questions)


def test_a_wrong_answer_is_noticed_but_not_named(company):
    fact = SECOND.FACTS[0]
    changed = SimpleNamespace(FACTS=[replace(fact, answer={"x": 1}), *SECOND.FACTS[1:]], by_query=SECOND.by_query, by_hand=SECOND.by_hand, __name__="x")
    with admin() as db, pytest.raises(SystemExit, match="1 answers do not fit") as stop:
        check(db, changed)
    assert fact.id not in str(stop.value)  # whoever starts a run should not get to know the questions


def test_no_company_question_comes_back(company):
    with admin() as db:
        older = asked(FIRST) | {words(case[-3]) for case in (*twenty(db), *easy(db), *thirty(db))}
    new = asked(SECOND)
    how_many, again = len(new), new & older  # worked out first: a failed assert prints all it was given, and nobody should see the new ones
    assert how_many == 60 and not again
    assert not {f.id for f in SECOND.FACTS} & {f.id for f in FIRST.FACTS}


def test_the_sets_have_the_same_mix():
    first, second = (Counter((f.who, f.needs, f.answer is None, len(f.wordings)) for f in questions.FACTS) for questions in (FIRST, SECOND))
    assert first == second


@pytest.mark.parametrize("size, left", [("the real file", 60), (210, 60), (150, 30)])
def test_no_public_question_is_drawn_twice(size, left, monkeypatch, tmp_path):
    if isinstance(size, int):
        monkeypatch.setattr(public_set, "QUESTIONS", tmp_path / "questions.csv")
        with open(public_set.QUESTIONS, "w", newline="") as f:
            csv.writer(f).writerows([("db_name", "question"), *((f"db{i % 7}", f"question {i}") for i in range(size))])
    elif not public_set.QUESTIONS.exists():
        pytest.skip("the public set is not in the cache folder")
    draws = [public_set.draw(), accuracy.draw(1), accuracy.draw(2)]
    assert [len(d) for d in draws] == [60, 60, left]
    assert len({(c["db_name"], words(c["question"])) for d in draws for c in d}) == 120 + left


def open_set(*args):
    return speed.open_run(speed.arguments("x").parse_args(["--through", "command", "--stop-at-usd", "1", *args]))


def test_two_sets_never_share_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(speed, "OUT", tmp_path)
    first, second = open_set("--questions", "1"), open_set()
    assert "questions_1" in first.path.name and "question set 1" in str(first)
    assert "questions_2" in second.path.name and "question set 2" in str(second)
    with pytest.raises(SystemExit, match="Name another file"):
        open_set("--questions", "1", "--run", str(second.path))
    older = tmp_path / "older.jsonl"  # from before there were two sets
    older.write_text(json.dumps({k: v for k, v in first.about.items() if k != "questions"}) + "\n")
    with pytest.raises(SystemExit, match="Name another file"):
        open_set("--run", str(older))


def test_a_smaller_public_draw_is_complete_and_said(monkeypatch, tmp_path):
    monkeypatch.setattr(speed, "OUT", tmp_path)
    run = open_set()
    done = {"status": "answered", "right": True, "cost": 0, "output": {}, "reference_is_empty": False}
    run.results = [{**done, "part": part, "round": n, "id": str(i), "fact": i // 2} for part, rounds, size in (("company", 5, 60), ("public", 3, 30))
                   for n in range(1, rounds + 1) for i in range(size)]
    passed, text, details = accuracy.result(run, 30)
    assert passed and "only 30 public questions were left" in text and details["run"]["questions"] == 2
    assert not accuracy.result(run)[0]
