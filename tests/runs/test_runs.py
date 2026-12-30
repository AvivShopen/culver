import pytest

from backbone.core import Core, Request
from backbone.models import Scripted
from backbone.runs import Saved, Store

FORM = {"type": "array", "items": {"type": "object", "properties": {"region": {"type": "string"}, "n": {"type": "integer"}}, "required": ["region", "n"]}}
SQL = "select region, count(*) as n from customers group by region order by region"


@pytest.fixture
def core(company):
    from backbone.knowledge import Postgres

    db = Postgres(company.READER, company.SECRET, open_tables=["products"])

    def script(calls, system, transcript):
        if "RESULT" not in transcript:
            return {"action": "fetch", "source": "database", "input": SQL}
        return {"action": "answer", "output": [{"region": "north", "n": 20}], "evidence": ["e1"]}

    return Core(Scripted(script), [db], company.permissions(), store=Store(company.ADMIN))


def test_save_then_repeat_without_a_model(company, core):
    saved = Saved(core, company.ADMIN)
    res = core.handle(Request(company.PEOPLE["ana"], "customers per region", FORM))
    saved.save("per-region", res, FORM, "dia")
    calls = core.model.calls
    assert saved.run("per-region", company.PEOPLE["ana"]).output == res.output
    assert [r["region"] for r in saved.run("per-region", company.PEOPLE["ben"]).output] == ["south"]
    assert core.model.calls == calls


def test_an_answer_the_model_changed_cannot_be_saved(company, core):
    res = core.handle(Request(company.PEOPLE["ana"], "customers per region", FORM))
    res.output = [{"region": "north", "n": 21}]
    with pytest.raises(ValueError, match="cannot be repeated"):
        Saved(core, company.ADMIN).save("wrong", res, FORM, "dia")


def test_a_run_belongs_to_its_caller(company, core):
    res = core.handle(Request(company.PEOPLE["ana"], "mine", FORM))
    with pytest.raises(PermissionError):
        core.handle(Request(company.PEOPLE["ben"], "mine", FORM), res.run_id)
