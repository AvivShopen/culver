import pytest

from backbone.core import SourceError
from backbone.knowledge import WebAPI
from tests.contracts import contract, source_contract

PATHS = [{"id": "shipments", "path": "/shipments/{order_id}", "about": "carrier of an order"}]


@pytest.fixture
def api(company):
    return WebAPI(company.start_service(), PATHS)


@contract
def test_contract(api, allow):
    source_contract(api, allow("ana"), allow("eli"), "/shipments/1001", "Norpost")


@pytest.mark.parametrize("path", ["/admin", "//evil.example/x", "http://evil.example/", "/shipments/1/../../admin", "/shipments/1?as=dia"])
def test_only_listed_paths(api, allow, path):
    who = allow("ana")
    with pytest.raises(SourceError, match="not available"):
        api.fetch(who[0], path, who[1])


def test_the_service_learns_who_is_asking(api, allow):
    who = allow("ben")
    with pytest.raises(SourceError, match="403"):
        api.fetch(who[0], "/shipments/1001", who[1])
