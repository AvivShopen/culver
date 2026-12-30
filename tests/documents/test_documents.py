from backbone.knowledge import Documents
from tests.contracts import contract, source_contract


@contract
def test_contract(company, allow):
    source_contract(Documents(company.DOCS), allow("eli"), allow("ana"), "pay bands", "CONFIDENTIAL-HR")


def test_the_best_match_comes_first(company, allow):
    who = allow("ana")
    assert Documents(company.DOCS).fetch(who[0], "hotel cap in Berlin", who[1])[0].ref.startswith("documents: travel")
