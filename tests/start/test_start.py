"""From a newcomer's command to an answer. The demo must work, and a mistake in the settings must never let somebody in."""
import contextlib
import sqlite3
import tomllib

import pytest
from starlette.testclient import TestClient

from culver import settings, start
from culver.core import Request
from culver.models import Scripted
from culver.settings import SettingsError, build, load
from tests.contracts import contract


def looks(source, text, seen):
    """A model that looks once and keeps what it is shown."""
    def reply(calls, system, transcript):
        seen.append(system + transcript)
        return {"action": "fetch", "source": source, "input": text} if calls == 1 else {"action": "refuse", "reason": "done"}
    return Scripted(reply)


def shown_to(key, source, text):
    seen = []
    setup = start.set_up(start.DEMO, looks(source, text, seen))
    setup.core.handle(Request(setup.keys[key], "q"))
    return "\n".join(seen)


@contract
@pytest.mark.parametrize("key, sees", [("owner", True), ("barista", False)])
def test_only_the_owner_sees_the_office(key, sees):
    shown = shown_to(key, "office", "wages barista earns")
    assert ("14.20" in shown) is sees and ("Wages" in shown) is sees  # not even that such a text exists


@contract
@pytest.mark.parametrize("key, shops", [("owner", 2), ("barista", 1)])
def test_a_barista_sees_only_the_sales_of_their_own_shop(key, shops):
    assert f'{{"n": {shops}}}' in shown_to(key, "numbers", "select count(distinct shop) as n from sales")


def test_every_example_of_the_demo_can_be_answered():
    assert "walnuts" in shown_to("barista", "handbook", "nut allergy cakes")
    assert '{"s": 32431.3}' in shown_to("owner", "numbers", "select sum(euros) as s from sales where day like '2026-12%'")


# --- settings ---

@pytest.fixture
def base(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("text")
    (tmp_path / "csv").mkdir()
    (tmp_path / "csv" / "t.csv").write_text("team,x\nred,1\n")
    with contextlib.closing(sqlite3.connect(tmp_path / "t.db")) as db:
        db.executescript("create table t (team text, x integer); insert into t values ('red', 1), ('blue', 2)")
    return tmp_path


FINE = """
[[people]]
name = "ana"
key = "k"
groups = ["hr"]
[[knowledge]]
name = "docs"
kind = "documents"
folder = "docs"
for = ["hr"]
"""


def built(text, base):
    return build(tomllib.loads(text), base, Scripted([]))


def test_the_smallest_settings(base):
    setup = built(FINE, base)
    assert setup.about == {"title": "Culver", "about": "", "examples": [], "people": []} and setup.keys["k"].claims == {"groups": ["hr"]}


@pytest.mark.parametrize("change, problem", [
    (('for = ["hr"]', ""), "needs: for"),
    (('for = ["hr"]', 'for = ["rh"]'), "nobody is in it"),
    (('for = ["hr"]', 'for = "hr"'), "list of texts"),
    (('for = ["hr"]', 'for = ["hr"]\nonly = ["hr"]'), "does not exist: only"),
    (('folder = "docs"', 'folder = "nowhere"'), "no folder"),
    (('folder = "docs"', 'folder = "csv"'), "nothing to read"),
    (('kind = "documents"', 'kind = "document"'), "needs a kind"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "tables"\nfolder = "csv"\nown_rows = { column = "taem", same_as = "team" }'), "no column 'taem'"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "tables"\nfolder = "csv"\nown_rows = { colum = "team", same_as = "team" }'), "needs: column"),
    (('key = "k"', 'key = ""'), "must be texts"),
    (('key = "k"', 'key = "env:NOT_SET_ANYWHERE"'), "NOT_SET_ANYWHERE is not set"),
    (('[[people]]\nname = "ana"\nkey = "k"\ngroups = ["hr"]', 'people = []'), "nobody can ask"),
    (('[[people]]', 'swich_people = true\n[[people]]'), "does not exist: swich_people"),
    (('[[people]]', '[[people]]\nname = "ben"\nkey = "k"\n[[people]]'), "same key"),
    (('[[people]]', '[[people]]\nname = "ana"\nkey = "other"\n[[people]]'), "same name"),
    (('name = "docs"', 'name = "*"'), "short name"),
    (('[[people]]', '[people]'), r"written as \[\[people\]\]"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "sqlite"\nfile = "no.db"\ntables = ["t"]'), "no file"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "sqlite"\nfile = "t.db"\ntables = ["t"]\nown_rows = { column = "taem", same_as = "team" }'), "no column 'taem'"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "sqlite"\nfile = "t.db"\ntables = "t"'), "list of texts"),
    (('kind = "documents"\nfolder = "docs"', 'kind = "web"\nurl = "http://127.0.0.1:9"\npaths = [{ path = "/x" }]'), "needs: about"),
])
def test_a_mistake_is_named_and_stops_the_start(base, change, problem):
    assert change[0] in FINE
    with pytest.raises(SettingsError, match=problem):
        built(FINE.replace(*change), base)


def test_a_sqlite_file_shows_people_only_their_own_rows(base):
    seen, own = [], 'own_rows = { column = "team", same_as = "team" }'
    text = FINE.replace('kind = "documents"\nfolder = "docs"', f'kind = "sqlite"\nfile = "t.db"\ntables = ["t"]\n{own}')
    setup = build(tomllib.loads(text.replace('key = "k"', 'key = "k"\nteam = "red"')), base, looks("docs", "select sum(x) as s from t", seen))
    setup.core.handle(Request(setup.keys["k"], "q"))
    assert '{"s": 1}' in seen[-1]


@contract
@pytest.mark.parametrize("nothing", ["{}", "[]", "false", '""'])
def test_an_empty_own_rows_never_lets_everybody_see_all(base, nothing):
    with pytest.raises(SettingsError, match="own_rows"):
        built(FINE.replace('kind = "documents"\nfolder = "docs"', f'kind = "tables"\nfolder = "csv"\nown_rows = {nothing}'), base)


@contract
def test_a_folder_for_a_few_cannot_lie_in_a_folder_for_everybody(base):
    (base / "docs" / "office").mkdir()
    (base / "docs" / "office" / "wages.md").write_text("wages")
    office = '\n[[knowledge]]\nname = "office"\nkind = "documents"\nfolder = "docs/../docs/office"\nfor = ["hr"]\n'
    built(FINE + office, base)  # the same people, so nobody gets to see more
    with pytest.raises(SettingsError, match="inside one another"):
        built(FINE.replace('for = ["hr"]', 'for = ["everyone"]') + office, base)
    with pytest.raises(SettingsError, match="inside one another"):
        built(office + FINE.replace('for = ["hr"]', 'for = ["everyone"]'), base)


def test_an_untidy_file_in_a_folder_of_ones_own_is_left_out(base, caplog):
    (base / "csv" / "bad.csv").write_text("A title\na,b\n1,2\n")
    assert "1 tables" in start.set_up(base, Scripted([])).about["about"] and "bad.csv" in caplog.text


def test_the_same_name_twice(base):
    with pytest.raises(SettingsError, match="there twice"):
        built(FINE + FINE.split('groups = ["hr"]')[1], base)


def test_passwords_come_from_the_environment(base, monkeypatch):
    monkeypatch.setenv("ANA_KEY", "from-outside")
    assert list(built(FINE.replace('"k"', '"env:ANA_KEY"'), base).keys) == ["from-outside"]


def test_people_are_listed_only_when_the_settings_say_so(base):
    assert built(FINE, base).about["people"] == []
    assert built("switch_people = true\n" + FINE, base).about["people"] == [{"name": "ana", "role": "", "key": "k"}]


def test_a_file_that_is_no_settings_file(tmp_path):
    (tmp_path / "culver.toml").write_text("this is = not = toml")
    with pytest.raises(SettingsError, match="cannot|can be read"):
        load(tmp_path / "culver.toml", Scripted([]))


# --- the command ---

def test_new_makes_a_setup_that_starts_and_overwrites_nothing(tmp_path, capsys):
    assert start.main(["new", str(tmp_path / "mine")]) == 0
    assert set(start.set_up(tmp_path / "mine", Scripted([])).keys) == {"owner", "barista"}
    (tmp_path / "mine" / "culver.toml").write_text("changed")
    assert start.main(["new", str(tmp_path / "mine")]) == 1
    assert (tmp_path / "mine" / "culver.toml").read_text() == "changed" and "already there" in capsys.readouterr().err


def test_a_folder_of_ones_own_gets_a_new_key_each_time(base):
    one, two = (start.set_up(base, Scripted([])) for _ in range(2))
    assert set(one.core.sources) == {"documents", "tables"} and one.about["about"] == "Ready to answer from 1 documents and 1 tables."
    assert len(next(iter(one.keys))) > 15 and set(one.keys) != set(two.keys)
    assert "people" not in one.about  # or anybody at this machine could read the key


def test_an_empty_folder_says_what_to_do(tmp_path):
    with pytest.raises(SettingsError, match="put .md, .txt, .pdf or .csv files there"):
        start.set_up(tmp_path, Scripted([]))


def test_a_model_that_does_not_answer_stops_the_start(tmp_path, capsys, monkeypatch):
    class Silent:
        def next(self, *a):
            raise RuntimeError("no key")

    monkeypatch.setattr(settings, "Claude", lambda *a, **k: Silent())
    assert start.main(["demo", "--no-browser"]) == 1
    assert "the model did not answer: no key" in capsys.readouterr().err


def test_only_the_names_of_this_machine_are_answered():
    with TestClient(start.app_of(start.set_up(start.DEMO, Scripted([])))) as c:
        for name, status in (("127.0.0.1:8000", 200), ("localhost:8000", 200), ("evil.example", 400)):
            assert c.get("/about", headers={"Host": name}).status_code == status, name


def test_a_port_in_use_is_named():
    with start.listen(0) as taken:
        taken.listen()
        with pytest.raises(SettingsError, match="is taken by another program"):
            start.listen(taken.getsockname()[1])
