from backbone.core import Caller, Core, Limits, Request
from backbone.knowledge import Images
from backbone.models import Scripted
from backbone.permissions import Everyone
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
