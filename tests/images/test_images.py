from backbone.knowledge import Images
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
