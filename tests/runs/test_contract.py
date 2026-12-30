"""What saved runs rely on: the result of the core, and how the database says that rows were left out."""
import pytest

from backbone.core import Core, Request
from backbone.knowledge import Postgres
from backbone.models import Scripted
from backbone.runs import Saved, Store
from tests.contracts import contract

SQL = "select sku from products order by sku"
FORM = {"type": "array"}


@pytest.fixture
def database(company):
    return Postgres(company.READER, company.SECRET, open_tables=["products"])


def ask(company, database):
    def script(calls, system, transcript):
        if "RESULT" not in transcript:
            return {"action": "fetch", "source": "database", "input": SQL}
        rows = database.fetch(company.PEOPLE["ana"], SQL, lambda action, resource: True)[0].rows
        return {"action": "answer", "output": rows, "evidence": ["e1"]}

    return Core(Scripted(script), [database], company.permissions(), store=Store(company.ADMIN))


@contract
def test_an_answer_of_the_core_can_be_saved_and_repeated(company, database):
    core, ana = ask(company, database), company.PEOPLE["ana"]
    result = core.handle(Request(ana, "every sku", FORM))
    saved = Saved(core, company.ADMIN)
    saved.save("contract-skus", result, FORM, "dia")
    assert saved.run("contract-skus", ana).output == result.output
    assert core.handle(Request(ana, "every sku", FORM), result.run_id).status == "answered"  # the stored run resumes


@contract
def test_rows_left_out_are_noticed(company, database):
    core, ana = ask(company, database), company.PEOPLE["ana"]
    database.max_rows = 2
    result = core.handle(Request(ana, "every sku", FORM))
    with pytest.raises(ValueError, match="row limit"):
        Saved(core, company.ADMIN).save("contract-cut", result, FORM, "dia")
