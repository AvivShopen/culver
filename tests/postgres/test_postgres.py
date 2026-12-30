import psycopg
import pytest

from backbone.core import SourceError
from backbone.knowledge import Postgres
from tests.contracts import contract, source_contract


@pytest.fixture(scope="module")
def db(company):
    return Postgres(company.READER, company.SECRET, open_tables=["products"], seconds=1)


@contract
def test_contract(db, allow):
    source_contract(db, allow("eli"), allow("ana"), "select employee, yearly_euros from salaries", "56200")


def regions(db, who, query="select distinct region from customers"):
    return {r["region"] for r in db.fetch(*[who[0], query, who[1]])[0].rows}


def test_each_caller_sees_only_their_rows(db, allow):
    assert regions(db, allow("ana")) == {"north"}
    assert regions(db, allow("dia")) == {"north", "south", "west"}


@pytest.mark.parametrize("setting", ["set_config('app.caller', 'eyJyb2xlIjogImRpcmVjdG9yIn0=.0', true)", "set_config('app.caller', '', true)"])
def test_the_model_cannot_become_someone_else(db, allow, setting):
    assert regions(db, allow("ana"), f"with a as materialized (select {setting} as x) select region from a, customers") <= {"north"}


@pytest.mark.parametrize("query", ["delete from orders", "select 1 as a; select 2 as b", "select pg_sleep(9)", "select 1 as a, 2 as a", "set role admin"])
def test_only_one_quick_select(db, allow, query):
    who = allow("ana")
    with pytest.raises(SourceError):
        db.fetch(who[0], query, who[1])


def test_unsafe_logins_are_refused(company):
    with pytest.raises(RuntimeError, match="bypass"):
        Postgres(company.ADMIN, company.SECRET)
    with psycopg.connect(company.ADMIN, autocommit=True) as c:
        c.execute("create view all_customers as select * from customers; grant select on all_customers to reader")
        try:
            with pytest.raises(RuntimeError, match="all_customers"):
                Postgres(company.READER, company.SECRET, open_tables=["products"])
        finally:
            c.execute("drop view all_customers")
