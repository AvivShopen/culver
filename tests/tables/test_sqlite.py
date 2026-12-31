"""A SQLite file as knowledge: what was not named stays out of reach, and an answer rests on the data of now."""
import sqlite3
import threading
from contextlib import closing

import pytest

from culver.core import Caller, SourceError
from culver.knowledge import SQLite
from tests.contracts import contract, source_contract

ALL, NONE = (lambda action, resource: True), (lambda action, resource: action != "read_all")
OWNER, NORTH = Caller("olga"), Caller("ben", {"shop": "north"})


def write(path, sql):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(sql)


@pytest.fixture
def file(tmp_path):
    write(tmp_path / "my shop.db", """create table sales (shop text, code text, euros real);
          insert into sales values ('north', '007', 1.5), ('south', 'SECRET', 2);
          create table logins (name text, password text); insert into logins values ('olga', 'HUNTER2');""")
    return tmp_path / "my shop.db"


@contract
def test_contract(file):
    source_contract(SQLite(file, ["sales"], own_rows=("shop", "shop")), (OWNER, ALL), (NORTH, NONE), "select * from sales", "SECRET")


@contract
def test_a_table_that_was_not_named_is_not_there(file):
    source = SQLite(file, ["sales"])
    assert "logins" not in source.describe(OWNER, ALL)
    with pytest.raises(SourceError, match="no such table"):
        source.fetch(OWNER, "select * from logins", ALL)


@pytest.mark.parametrize("mode", ["delete", "wal"])
def test_an_answer_rests_on_the_data_of_now(file, mode):
    write(file, f"pragma journal_mode = {mode}")
    source = SQLite(file, ["sales"])
    count = lambda: source.fetch(OWNER, "select count(*) as n from sales", ALL)[0].rows[0]["n"]
    assert count() == 2
    for n in range(3, 8):
        write(file, "insert into sales values ('north', 'x', 1)")
        assert count() == n


def test_nothing_is_read_again_while_nothing_has_changed(file, monkeypatch):
    source, reads = SQLite(file, ["sales"]), []
    monkeypatch.setattr(source, "_read", lambda: reads.append(1))
    source.describe(OWNER, ALL)
    source.fetch(OWNER, "select 1 as x", ALL)
    assert not reads


def test_values_keep_the_kind_they_have_in_the_file(file):
    assert SQLite(file, ["sales"]).fetch(OWNER, "select code, euros from sales limit 1", ALL)[0].rows == [{"code": "007", "euros": 1.5}]
    write(file, "delete from sales; insert into sales values ('north', '12', 1)")  # in a CSV file this would be a number
    assert SQLite(file, ["sales"]).fetch(OWNER, "select code from sales", ALL)[0].rows == [{"code": "12"}]


def test_the_file_cannot_be_changed(file):
    source = SQLite(file, ["sales"])
    for sql in ("delete from sales", "drop table sales", "insert into sales values ('a', 'b', 1)"):
        with pytest.raises(SourceError):
            source.fetch(OWNER, sql, ALL)
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("select count(*) from sales").fetchone() == (2,)


def test_many_can_ask_while_the_shop_goes_on(file):
    source, problems = SQLite(file, ["sales"], own_rows=("shop", "shop")), []

    def ask():
        try:
            for _ in range(5):
                assert "SECRET" not in source.fetch(NORTH, "select * from sales", NONE)[0].content
        except Exception as e:
            problems.append(e)

    threads = [threading.Thread(target=ask) for _ in range(4)]
    [t.start() for t in threads]
    for _ in range(10):
        write(file, "insert into sales values ('south', 'SECRET', 1)")
    [t.join() for t in threads]
    assert not problems


@pytest.mark.parametrize("name, tables, problem", [
    ("no.db", ["sales"], "there is no file"), ("my shop.db", ["sale"], "no such table"), ("my shop.db", [], "name the tables"),
    ("my shop.db", "sales", "name the tables")])
def test_a_mistake_is_named_at_the_start(file, name, tables, problem):
    with pytest.raises(ValueError, match=problem):
        SQLite(file.with_name(name), tables)


def test_another_file_in_its_place_is_noticed(file, tmp_path):
    source, new = SQLite(file, ["sales"]), tmp_path / "backup.db"
    write(new, "create table sales (shop text); insert into sales values ('restored')")
    new.replace(file)
    assert "restored" in source.fetch(OWNER, "select * from sales", ALL)[0].content
    write(file, "insert into sales values ('later')")
    assert "later" in source.fetch(OWNER, "select * from sales", ALL)[0].content


@pytest.mark.parametrize("harm", [lambda f: write(f, "alter table sales rename to old"), lambda f: f.unlink(), lambda f: f.write_text("x" * 5000)])
def test_a_file_that_cannot_be_read_is_said_and_stops_nothing_else(file, harm):
    source = SQLite(file, ["sales"])
    harm(file)
    assert "cannot be read" in source.describe(OWNER, ALL)
    with pytest.raises(SourceError, match="cannot be read"):
        source.fetch(OWNER, "select * from sales", ALL)


def test_a_locked_file_is_said_soon(file):
    source = SQLite(file, ["sales"])
    with closing(sqlite3.connect(file, isolation_level=None)) as db:
        db.execute("begin exclusive")
        with pytest.raises(SourceError, match="cannot be read"):
            source.fetch(OWNER, "select * from sales", ALL)
        db.execute("rollback")
    assert source.fetch(OWNER, "select 1 as x", ALL)[0].rows == [{"x": 1}]


def test_a_text_that_is_no_text_does_not_show_the_row_of_somebody_else(file):
    write(file, "insert into sales values ('south', cast(x'534543524554ff' as text), 1)")
    source = SQLite(file, ["sales"], own_rows=("shop", "shop"))
    assert "SECRET" not in source.describe(NORTH, NONE) + source.fetch(NORTH, "select * from sales", NONE)[0].content


def test_a_text_in_a_column_of_numbers_is_said(file):
    write(file, "insert into sales values ('north', 'a', 'n/a'), ('north', 'b', x'00')")
    about = SQLite(file, ["sales"]).describe(OWNER, ALL)
    assert '"euros" real -- some rows hold a text such as \'n/a\'' in about and about.count("some rows hold") == 1


@pytest.mark.parametrize("sql, unread", [
    ("select code from sales where shop = 'south'", "sales.euros"), ("select * from sales where shop = 'south'", None),
    ("select s.code, s.shop from sales s join sales t on s.shop = t.shop where s.shop = 'south'", "sales.euros"),
    ("select code from sales", None), ("select sum(euros) as s from sales", None), ("select count(*) as n from sales", None)])
def test_a_look_at_one_thing_says_what_it_did_not_read(file, sql, unread):
    """Or a model that forgot to read the complaint says that there was none."""
    content = SQLite(file, ["sales"]).fetch(OWNER, sql, ALL)[0].content
    assert (f"(not read: {unread}. " in content) if unread else "not read" not in content
