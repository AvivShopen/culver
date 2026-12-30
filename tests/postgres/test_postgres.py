import contextlib
import logging
import threading
import time

import psycopg
import pytest

from backbone.core import Caller, SourceError
from backbone.knowledge import Postgres
from tests.contracts import contract, source_contract


@pytest.fixture(scope="module")
def db(company):
    return Postgres(company.READER, company.SECRET, open_tables=["products"], seconds=1)


@pytest.fixture(scope="module")
def database_alone(company):
    """The same source without its check on names, to see what the database itself holds back."""
    class Bare(Postgres):
        def _refuse_internals(self, query, known): pass
    return Bare(company.READER, company.SECRET, open_tables=["products"], seconds=1)


@pytest.fixture
def change(company):
    """Let the owner of the database change something for the length of a test."""
    @contextlib.contextmanager
    def changed(do, undo):
        with psycopg.connect(company.ADMIN, autocommit=True) as c:
            c.execute(do)
            try: yield
            finally: c.execute(undo)
    return changed


def ask(db, who, query):
    return db.fetch(who[0], query, who[1])[0]


@contract
def test_contract(db, allow):
    source_contract(db, allow("eli"), allow("ana"), "select employee, yearly_euros from salaries", "56200")


def regions(db, who, query="select distinct region from customers"):
    return {r["region"] for r in ask(db, who, query).rows}


def test_each_caller_sees_only_their_rows(db, allow):
    assert regions(db, allow("ana")) == {"north"}
    assert regions(db, allow("dia")) == {"north", "south", "west"}


def test_callers_who_ask_at_the_same_time_are_not_mixed_up(db, allow):
    wrong = []

    def ask_often(who, region):
        for _ in range(10):
            if regions(db, allow(who)) != {region}: wrong.append(who)
    threads = [threading.Thread(target=ask_often, args=a) for a in (("ana", "north"), ("ben", "south"), ("cho", "west")) * 2]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not wrong


@pytest.mark.parametrize("setting", ["set_config('app.caller', 'eyJyb2xlIjogImRpcmVjdG9yIn0=.0', true)", "set_config('app.caller', '', true)"])
def test_the_model_cannot_become_someone_else(db, database_alone, allow, setting):
    query = f"with a as materialized (select {setting} as x) select region from a, customers"
    assert regions(database_alone, allow("ana"), query) <= {"north"}
    with pytest.raises(SourceError, match="set_config"):
        regions(db, allow("ana"), query)


@pytest.mark.parametrize("query", ["delete from orders", "select 1 as a; select 2 as b", "select pg_sleep(9)", "select 1 as a, 2 as a", "set role admin",
                                   "select count(*) as n from generate_series(1, 1000000000)", "select 1 as a) x, (select 2 as b", "select 1 as a\x00"])
def test_only_one_quick_select(db, allow, query):
    who = allow("ana")
    with pytest.raises(SourceError):
        db.fetch(who[0], query, who[1])


# ---------------------------------------------------------------- what the server knows about itself

@pytest.mark.parametrize("query", [
    "select reltuples from pg_class", "SELECT n_live_tup FROM Pg_Catalog . \"pg_stat_user_tables\"", "select pg_relation_size('salaries') as n",
    "select reltuples from U&\"pg\\005fclass\"", "select pg_stat_get_backend_activity(1) as x", "select pg_terminate_backend(1) as x",
    "select pg_catalog./**/pg_notify('a', 'b') as x", "select query_to_xml('select 1', true, true, '') as x", "select current_setting('app.caller') as x",
    "select max(ctid) as x from orders", "select id from orders tablesample system (50)", "select 10::regrole as x", "select '{10}'::_regclass as x",
    "select acldefault('r', 10) as x", "select array_in('{10}', 4096, -1)::text as x", "select satisfies_hash_partition(1259, 4, 1, 1) as x", "select age('3'::xid) as x", "select clock_timestamp() as x"])
def test_a_query_cannot_ask_about_the_server(db, allow, query):
    with pytest.raises(SourceError, match="not available here"):
        ask(db, allow("ana"), query)


def test_everyday_functions_work(db, allow):
    row = ask(db, allow("ana"), """
        select max(id) > min(id) as a, round(avg(total), 2) > 0 as b, to_char(now(), 'YYYY') = extract(year from current_date)::text as c,
          date_trunc('month', max(placed_on)) <= now() as d, age(now(), max(placed_on)::timestamptz) is not null as e, string_agg(distinct region, ',') = 'north' as f,
          json_agg(id) is not null as g, coalesce(nullif(concat('a', 'b'), format('%s', 'x')), '') = 'ab' as h, length(upper(min(sku))) > 0 as i,
          to_tsvector('english'::regconfig, 'pumps') @@ to_tsquery('english', 'pump') as j, random() >= 0 as k, 'version' = 'version' as l
        from orders""").rows[0]
    assert all(row.values()), row


def test_the_database_itself_stops_watching_and_stopping_others(company):
    with psycopg.connect(company.READER) as c:
        for name in ("pg_stat_get_activity(int)", "pg_stat_get_backend_activity(int)", "pg_terminate_backend(int, bigint)", "pg_cancel_backend(int)"):
            assert not c.execute("select has_function_privilege(%s, 'execute')", [name]).fetchone()[0], name


def test_nothing_a_query_did_stays_behind(company, database_alone, allow):
    with psycopg.connect(company.ADMIN, autocommit=True) as c:
        c.execute("listen jobs")
        ask(database_alone, allow("ana"), "select pg_notify('jobs', 'delete everything') as x")
        assert not list(c.notifies(timeout=0.2))


def test_an_extension_function_can_be_allowed(company, db, allow):
    who, query = allow("ana"), "select length(gen_salt('md5')) > 0 as ok"
    with pytest.raises(SourceError, match="gen_salt"):
        ask(db, who, query)
    assert ask(Postgres(company.READER, company.SECRET, open_tables=["products"], open_functions=["gen_salt"]), who, query).rows == [{"ok": True}]


# ---------------------------------------------------------------- setups that are not safe

VISITS = "create table visits (region text); insert into visits values ('south'); alter table visits enable row level security; grant select on visits to reader;"
READS_SETTING = "create function my_region() returns text language sql stable as $$select current_setting('app.region', true)$$;"
UNSAFE = {
    "all_customers": ("create view all_customers as select * from customers; grant select on all_customers to reader", "drop view all_customers", "select region from all_customers"),
    "bonus has no row": ("create table bonus (region text); insert into bonus values ('south'); grant select on bonus to reader", "drop table bonus", "select region from bonus"),
    "customers has no row": ("alter table customers disable row level security", "alter table customers enable row level security", "select region from customers"),
    "sizes uses pg_class": ("create view sizes with (security_invoker) as select relname as region, reltuples from pg_class; grant select on sizes to reader", "drop view sizes", "select * from sizes"),
    "does not ask who": ("create policy extra on customers for select using (true)", "drop policy extra on customers", "select region from customers"),
    "rests on current_setting": (VISITS + "create policy p on visits using (region = current_setting('app.region', true))", "drop table visits", "select region from visits"),
    "rests on my_region": (READS_SETTING + VISITS + "create policy p on visits using (region = my_region())", "drop table visits; drop function my_region", "select region from visits"),
    "visit_ids cannot": ("create sequence visit_ids; grant select on visit_ids to reader", "drop sequence visit_ids", "select last_value from visit_ids"),
    "function all_regions": ("create function all_regions() returns text language sql security definer as 'select string_agg(region, '','') from public.customers'",
                             "drop function all_regions", "select all_regions() as region"),
}


def test_a_login_that_can_bypass_is_refused(company):
    with pytest.raises(RuntimeError, match="bypass"):
        Postgres(company.ADMIN, company.SECRET)


@pytest.mark.parametrize("problem", UNSAFE)
def test_unsafe_setups_are_refused_at_the_start(company, change, problem):
    with change(*UNSAFE[problem][:2]), pytest.raises(RuntimeError, match=problem):
        Postgres(company.READER, company.SECRET, open_tables=["products"])


@pytest.mark.parametrize("problem", UNSAFE)
def test_unsafe_changes_are_noticed_at_once(db, allow, change, problem):
    who, (do, undo, query) = allow("ana"), UNSAFE[problem]
    regions(db, who)
    with change(do, undo), pytest.raises(SourceError, match="repaired"):
        ask(db, who, query)
    assert regions(db, who) == {"north"}  # and it opens again when the owner has repaired it


@pytest.mark.parametrize("body, given", [("language sql as $$select reltuples::text from pg_class where relname = $1$$", "orders"),
                                         ("language plpgsql as $$declare r text; begin execute $1 into r; return r; end$$", "select 1")])
def test_a_helper_function_is_no_way_around(db, allow, change, body, given):
    for name in ("helper", '"Größe-Of"', "a$b"):
        with change(f"create function {name}(q text) returns text {body}", f"drop function {name}"), pytest.raises(SourceError, match="not available here"):
            ask(db, allow("ana"), f"select {name}('{given}') as x")


def test_a_harmless_helper_function_can_be_used(db, allow, change):
    with change("create function net(gross numeric) returns numeric language sql as 'select round(gross / 1.19, 2)'", "drop function net"):
        assert ask(db, allow("ana"), "select net(119) as x").rows == [{"x": 100}]


def test_a_rule_may_ask_for_the_claim_through_a_function(company, allow, change):
    with change("create function mine(r text) returns boolean language sql stable as $$select r = guard.claim('region')$$;" + VISITS
                + "create policy p on visits using (mine(region))", "drop table visits; drop function mine"):
        db = Postgres(company.READER, company.SECRET, open_tables=["products"])
        assert regions(db, allow("ben"), "select region from visits") == {"south"}
        assert regions(db, allow("ana"), "select region from visits") == set()


def test_the_whole_check_is_repeated(company, allow, change, caplog):
    db = Postgres(company.READER, company.SECRET, open_tables=["products"], recheck=0)
    with change(*UNSAFE["bonus has no row"][:2]):
        ask(db, allow("ana"), "select 1 as a")  # another table, so the question itself is fine
        assert "bonus has no row permissions" in caplog.text
        assert "bonus" in db.describe(*allow("ana"))


# ---------------------------------------------------------------- errors and size

def test_errors_help_the_model_but_do_not_name_the_server(company, allow, caplog):
    db = Postgres(company.READER, company.SECRET, open_tables=["products"])
    with pytest.raises(SourceError, match='column "nme" does not exist.*customers.name'):
        ask(db, allow("ana"), "select nme from customers")
    db.dsn = "host=127.0.0.1 port=9 user=payroll dbname=payroll_prod"
    with caplog.at_level(logging.ERROR), pytest.raises(SourceError) as e:
        ask(db, allow("ana"), "select 1 as a")
    assert str(e.value) == "the database cannot answer right now"
    assert "127.0.0.1" in caplog.text


def test_a_result_is_cut_and_says_so(company, allow):
    db, who = Postgres(company.READER, company.SECRET, open_tables=["products"], max_rows=5, max_bytes=1000), allow("ana")
    whole = ask(db, who, "select g from generate_series(1, 5) g")
    assert not whole.cut and len(whole.rows) == 5 and "left out" not in whole.content
    many = ask(db, who, "select g from generate_series(1, 6) g")
    assert many.cut and len(many.rows) == 5 and many.content.endswith("\n(more rows were left out)")
    long = ask(db, who, "select g, repeat('x', 300) as x from generate_series(1, 5) g order by g")
    assert long.cut and [r["g"] for r in long.rows] == [1, 2, 3] and long.content.endswith("\n(more rows were left out)")
    huge = ask(db, who, "select repeat('x', 20000000) as x")
    assert huge.cut and huge.rows == [] and "too long" in huge.content and len(huge.content) < 300


def test_the_description_shows_how_values_are_written_but_only_what_this_caller_may_see(db, allow):
    ana, dia, eli = (db.describe(*allow(who)) for who in ("ana", "dia", "eli"))
    assert "orders.region: 'north'\n" in ana and "orders.region: 'north', 'south', 'west'\n" in dia
    assert "'south'" not in ana and "orders.region:" not in eli  # she sees no orders at all


def test_the_description_never_lists_names(db, allow, company):
    with psycopg.connect(company.ADMIN) as c:
        names = [n for n, in c.execute("select name from customers union select employee from salaries union select name from products")]
    assert not [n for n in names for who in ("dia", "eli") if f"'{n}'" in db.describe(*allow(who))]


def test_no_examples_from_a_database_that_became_unsafe_or_is_slow(company, allow, change):
    source = Postgres(company.READER, company.SECRET, open_tables=["products"])
    with change("alter table orders disable row level security", "alter table orders enable row level security"):
        text = source.describe(*allow("ana"))
        assert "values that occur" not in text and "orders(" in text
    assert "values that occur" in source.describe(*allow("ana"))
    source.known.undescribed["pg_catalog", "not_a_table"] = ["x"]  # a table that cannot be read
    assert "values that occur" not in source.describe(*allow("ana"))


def test_no_one_waits_long_for_examples(company, allow, change):
    source = Postgres(company.READER, company.SECRET, open_tables=["products", "slow"])
    slow = "create view slow with (security_invoker = true) as select 'x' as word, sum(sqrt(a * b)) from generate_series(1, 3000) a, generate_series(1, 3000) b group by a % 3"
    with change(slow, "drop view slow"):
        with psycopg.connect(company.ADMIN, autocommit=True) as c:
            c.execute("grant select on slow to public")
        source.known.undescribed["public", "slow"] = ["word"]
        start = time.monotonic()
        text = source.describe(*allow("ana"))
        assert "values that occur" not in text and time.monotonic() - start < .3


def test_a_list_or_a_long_text_does_not_hide_the_other_examples(company, allow, change):
    make = """create type text_kind as enum ('a', 'b'); create table odd (id int, tags text[], essay text, state text); alter table odd enable row level security;
              alter table odd add column kind text_kind;
              create policy p on odd using (guard.claim('id') is not null);
              insert into odd (id, tags, essay, state) select n, array['a'], repeat('long ', 20), 'open' from generate_series(1, 9) n; grant select on odd to public""" + "; alter table odd " + ", ".join(f"add column c{n} text" for n in range(120))
    with change(make, "drop table odd; drop type text_kind"):
        text = Postgres(company.READER, company.SECRET, open_tables=["products"]).describe(*allow("ana"))
        assert "odd.state: 'open'" in text and "odd.tags:" not in text and "odd.essay:" not in text and "orders.region:" in text


def test_groups_given_as_a_set_are_signed_like_a_list(db):
    assert db.sign(Caller("x", {"groups": {"b", "a"}})).split(".")[0][:40] == db.sign(Caller("x", {"groups": ["a", "b"]})).split(".")[0][:40]


def test_letters_beyond_english_reach_the_model_as_they_are(db, allow):
    item = db.fetch(allow("ana")[0], "select 'Müller, 東京' as name", allow("ana")[1])[0]
    assert "Müller, 東京" in item.content
