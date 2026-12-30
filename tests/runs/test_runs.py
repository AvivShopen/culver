from dataclasses import asdict

import pytest

from backbone.core import Core, Request, Result, today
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


def answered(core, caller, sql, shape=lambda rows: rows):
    """A finished answer that is what one fetch of this query returned."""
    allow = lambda action, resource: True
    items = core.sources["database"].fetch(caller, sql, allow)
    step = {"kind": "fetched", "source": "database", "input": sql, "items": [asdict(i) for i in items]}
    return Result("answered", output=shape(items[0].rows), steps=[step], caller=caller)


SKUS = "select sku from products order by sku"
ROWS = {"type": "array"}
ONE = {"type": "object"}


def test_an_answer_cut_off_at_the_row_limit_is_never_given_or_saved(company, core):
    saved, ana = Saved(core, company.ADMIN), company.PEOPLE["ana"]
    saved.save("all-skus", answered(core, ana, SKUS), ROWS, "dia")
    core.sources["database"].max_rows = 5  # the same as the table growing past the limit
    again = saved.run("all-skus", ana)
    assert again.status == "invalid" and "row limit" in again.reason
    with pytest.raises(ValueError, match="row limit"):
        saved.save("cut-skus", answered(core, ana, SKUS), ROWS, "dia")


def test_a_single_result_says_why_when_the_caller_has_no_row_or_many(company, core):
    saved, sql = Saved(core, company.ADMIN), "select region from customers group by region order by region"
    saved.save("my-region", answered(core, company.PEOPLE["ana"], sql, lambda rows: rows[0]), ONE, "dia")
    assert "no rows" in saved.run("my-region", company.PEOPLE["eli"]).reason
    assert "3 rows" in saved.run("my-region", company.PEOPLE["dia"]).reason


def test_a_name_can_only_be_saved_once(company, core):
    saved, ana = Saved(core, company.ADMIN), company.PEOPLE["ana"]
    saved.save("taken", answered(core, ana, SKUS), ROWS, "dia")
    with pytest.raises(ValueError, match="already"):
        saved.save("taken", answered(core, ana, SKUS + " desc"), ROWS, "ben")
    assert saved.run("taken", ana).output[0] == {"sku": "CHM-1"}


@pytest.mark.parametrize("sql", [
    "select sku from products",
    "select sku from (select sku from products order by sku) p",
    "select sku, rank() over (order by list_price) from products -- order by sku",
])
def test_a_list_with_no_fixed_order_cannot_be_saved(company, core, sql):
    with pytest.raises(ValueError, match="order"):
        Saved(core, company.ADMIN).save("unordered", answered(core, company.PEOPLE["ana"], sql), ROWS, "dia")


def test_a_source_that_was_removed_fails_clearly(company, core):
    saved, ana = Saved(core, company.ADMIN), company.PEOPLE["ana"]
    saved.save("orphan", answered(core, ana, SKUS), ROWS, "dia")
    del core.sources["database"]
    assert saved.run("orphan", ana).status == "invalid"


@pytest.mark.parametrize("sql", [
    "select id from customers where region = 'north' order by id",
    "select id from customers where region ilike '%North%' order by id",
])
def test_an_answer_tied_to_the_asker_cannot_be_saved(company, core, sql):
    res = answered(core, company.PEOPLE["ana"], sql)
    with pytest.raises(ValueError, match="wrong for others"):
        Saved(core, company.ADMIN).save("tied", res, ROWS, "dia")


def test_an_answer_tied_to_today_cannot_be_saved(company, core):
    res = answered(core, company.PEOPLE["ana"], f"select id from orders where placed_on < '{today()}' order by id limit 3")
    with pytest.raises(ValueError, match="wrong tomorrow"):
        Saved(core, company.ADMIN).save("dated", res, ROWS, "dia")
