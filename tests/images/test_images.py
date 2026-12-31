import os

import pytest

from culver.core import Caller, Core, Limits, ModelError, Request
from culver.knowledge import Images
from culver.models import Scripted
from culver.permissions import Everyone
from tests.contracts import contract, source_contract


class Eyes:
    def look(self, path, question):
        return f"{path} shows 22 pieces", 0.002


@contract
def test_contract(company, allow):
    pictures = [{"id": "note-7", "title": "delivery note", "path": "note.png"}]
    source_contract(Images(pictures, Eyes()), allow("ana"), allow("eli"), "note-7 | how many?", "22 pieces")


def test_the_cost_of_looking_is_reported(company, allow):
    who = allow("ana")
    source = Images([{"id": "note-7", "title": "delivery note", "path": "note.png"}], Eyes())
    assert source.fetch(who[0], "note-7 | how many?", who[1])[0].cost == 0.002


def test_a_look_that_may_cost_too_much_is_not_taken(company, allow):
    class Dear(Eyes):
        looked = 0

        def most_to_look(self, question):
            return .20

        def look(self, path, question):
            self.looked += 1
            return "22 pieces", .15

    eyes, look = Dear(), {"action": "fetch", "source": "images", "input": "note-7 | how many?"}
    core = Core(Scripted([look] * 5), [Images([{"id": "note-7", "title": "delivery note", "path": "note.png"}], eyes)], Everyone())
    result = core.handle(Request(Caller("ana"), "how many pieces?", limits=Limits(cost_usd=.25)))
    assert (result.status, eyes.looked, result.cost_usd) == ("limit", 1, .15)


def test_a_model_that_cannot_say_what_a_look_costs(company, allow):
    source = Images([], Eyes())
    assert source.most(None, "note-7 | how many?") is None


class Counting(Eyes):
    def __init__(self):
        self.looked = []

    def look(self, path, question):
        self.looked.append(os.path.basename(path))
        if path.endswith("broken.png"):
            raise ModelError("cannot see", cost=.01)
        return f"{os.path.basename(path)} shows 22 pumps", 0.002


@pytest.fixture
def pictures(tmp_path):
    for name in ("note", "chart", "secret"):
        (tmp_path / f"{name}.png").write_bytes(b"x")
    return Images([{"id": n, "title": f"the {n} from the harbour", "path": str(tmp_path / f"{n}.png")} for n in ("note", "chart", "secret")], Counting())


def everything(action, resource):
    return True


def test_a_picture_is_read_as_a_whole_only_once(pictures):
    first, again = (pictures.fetch(None, "note", everything)[0] for _ in range(2))
    assert first.content == again.content and (first.cost, again.cost) == (.002, 0) and pictures.eyes.looked == ["note.png"]
    assert pictures.fetch(None, "note | how many?", everything)[0].cost == .002  # a question of its own is a look of its own


def test_a_picture_that_changed_is_read_again(pictures):
    pictures.fetch(None, "note", everything)
    os.utime(pictures.images[0]["path"], ns=(1, 1))
    pictures.fetch(None, "note", everything)
    assert pictures.eyes.looked == ["note.png"] * 2


def test_the_price_does_not_tell_which_pictures_there_are(pictures):
    pictures.eyes.most_to_look = lambda question: .2
    pictures.read_ahead()
    assert {pictures.most(None, asked) for asked in ("secret", "secret | how many?", "no such picture")} == {.2}


def test_only_pictures_read_ahead_are_found_for_a_request(pictures):
    assert pictures.first_look(None, "what is on the note?", everything) == []
    assert pictures.read_ahead() == (3, pytest.approx(.006)) and pictures.read_ahead() == (3, 0)
    assert pictures.first_look(None, "what is on the note?", everything)[0] == "note"


def test_a_picture_that_someone_may_not_see_is_not_found_for_them(pictures):
    pictures.read_ahead()
    assert pictures.first_look(None, "secret pumps", lambda action, resource: resource["id"] != "secret") != ["secret"]
    assert "secret" not in pictures.first_look(None, "secret pumps", lambda action, resource: resource["id"] != "secret")


def test_a_model_that_cannot_see_is_not_asked_for_every_picture(pictures):
    for n in range(5):
        pictures.images.insert(0, {"id": f"x{n}", "title": "x", "path": f"{n}broken.png"})
    assert pictures.read_ahead() == (0, .03) and len(pictures.eyes.looked) == 3


def test_one_broken_picture_does_not_stop_the_others(pictures):
    pictures.images[1]["path"] += "broken.png"
    assert pictures.read_ahead() == (2, pytest.approx(.014))
