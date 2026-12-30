"""The arithmetic behind claims 14 and 15: every pass mark is tried where it is just met and where it just fails."""
import pytest

from proofs import p14_speed as speed
from proofs import p15_accuracy as accuracy
from tests.contracts import contract


def requests(part="company", rounds=5, one=4.0, several=4.0, own=.01, slow_round=1.0):
    """60 questions a round, the first 40 with one source. Round 3 takes slow_round times as long."""
    return [{"part": part, "round": n, "id": str(i), "sources": 1 if i < 40 else 2, "status": "answered", "right": True, "own_seconds": own,
             "seconds": (one if i < 40 else several) * (slow_round if n == 3 else 1)} for n in range(1, rounds + 1) for i in range(60)]


def saved(seconds=.01):
    return [{"part": "saved", "status": "answered", "seconds": seconds}] * 1000


def met(company, load, repeats):
    return [m["met"] for m in speed.marks(company, load, repeats)]


@pytest.mark.parametrize("how_many, place", [(1, 1), (20, 19), (21, 20), (60, 57), (300, 285), (1000, 950)])
def test_p95_is_the_time_within_which_95_of_100_were_done(how_many, place):
    assert speed.within_share(list(range(how_many, 0, -1)), 95) == place


def test_calls_side_by_side_are_waited_for_once():
    calls = [{"began": 1, "ended": 5}, {"began": 2, "ended": 3}, {"began": 4, "ended": 6}, {"began": 8, "ended": None}]
    assert speed.waited(calls, 0, 10) == 7


@contract
def test_speed_just_good_enough():
    assert met(requests(one=5.0, several=8.0, own=.1), requests("load", one=5.0, several=12.0), saved(.2)) == [True] * 6
    assert met(requests(), requests("load"), saved()) == [True] * 6


@pytest.mark.parametrize("mark, company, load, repeats", [
    (0, requests(one=5.01), requests("load"), saved()),
    (1, requests(several=8.01), requests("load", several=8.0), saved()),
    (3, requests(), requests("load", one=6.01, several=6.01), saved()),
    (4, requests(), requests("load"), saved(.201)),
    (5, requests(own=.101), requests("load"), saved()),
])
def test_speed_just_too_slow(mark, company, load, repeats):
    assert [i for i, ok in enumerate(met(company, load, repeats)) if not ok] == [mark]


def test_one_slow_round_is_not_steady():
    # 15 of 300 may be slow before the p95 of all rounds moves, but four slow ones already move the p95 of one round
    company = requests()
    for r in [r for r in company if r["round"] == 3][:4]:
        r["seconds"] = 5.0
    assert met(company, requests("load"), saved())[2]  # 1.25 times
    for r in [r for r in company if r["round"] == 3][:4]:
        r["seconds"] = 5.01
    assert not met(company, requests("load"), saved())[2]


def test_failing_fast_is_not_being_fast():
    company = requests()
    for r in company[:40][:11]:  # 11 of the 200 with one source
        r["seconds"], r["status"] = .1, "model_error"
    first = speed.marks(company, requests("load"), saved())[0]
    assert not first["met"] and first["measured"] == "a failed request"


def test_nothing_measured_is_nothing_proven():
    assert met([], [], []) == [False] * 6
    assert not any(m["met"] for m in accuracy.marks([], []))


def verdicts(company=0, public=0, one_round=0, status="refused"):
    """Accuracy marks when so many company and public questions are wrong in every round, and so many more in round 1 only."""
    sets = requests(), requests("public", rounds=3)
    for rs, wrong, once in ((sets[0], company, one_round), (sets[1], public, 0)):
        for r in rs:
            if int(r["id"]) < wrong or (r["round"] == 1 and int(r["id"]) < wrong + once):
                r["right"], r["status"] = False, status
    return [m["met"] for m in accuracy.marks(*sets)]


def test_accuracy_just_good_enough():
    assert verdicts(company=3, public=6) == [True] * 5
    assert verdicts(one_round=4) == [True] * 5
    assert verdicts(public=3, status="answered") == [True] * 5  # 9 of 480 wrong but given as right


@pytest.mark.parametrize("marks, wrong", [
    ([0], {"company": 4}), ([2], {"public": 7}), ([1], {"one_round": 5}), ([1, 3], {"one_round": 7}), ([4], {"public": 4, "status": "answered"}),
])
def test_accuracy_just_not_good_enough(marks, wrong):
    assert [i for i, ok in enumerate(verdicts(**wrong)) if not ok] == marks
