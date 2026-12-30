import os

import pytest

worker = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
os.environ["BACKBONE_DB"] = f"test_{os.getpid() if worker == 'gw0' else os.getppid()}_{worker}"  # nobody shares a test database

from proofs import company as _company  # noqa: E402


def pytest_configure(config):
    # several features have a test_contract.py, and the default way of importing cannot tell them apart
    config.option.importmode = "importlib"


@pytest.fixture(scope="session")
def company():
    """The invented company, with its own database."""
    import psycopg

    _company.build_db()
    with psycopg.connect(_company.ADMIN) as db:
        _company.build_pictures(db)
    yield _company
    with psycopg.connect(f"{_company.HOST} user=admin dbname=postgres", autocommit=True) as c:
        c.execute(f"drop database if exists {_company.DB} with (force)")


@pytest.fixture
def allow(company):
    system = company.permissions()
    return lambda who: (company.PEOPLE[who], lambda action, resource: system.allowed(company.PEOPLE[who], action, resource))
