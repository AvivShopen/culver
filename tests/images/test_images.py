from backbone.knowledge import Images
from tests.contracts import contract, source_contract


class Eyes:
    def look(self, path, question):
        return f"{path} shows 22 pieces", 0.0


@contract
def test_contract(company, allow):
    pictures = [{"id": "note-7", "title": "delivery note", "path": "note.png"}]
    source_contract(Images(pictures, Eyes()), allow("ana"), allow("eli"), "note-7 | how many?", "22 pieces")
