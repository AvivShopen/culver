"""Tables from CSV files. Above all: what a person may not see is not there, however cleverly they ask."""
import json
import time

import pytest

from culver.core import Caller, SourceError
from culver.knowledge import Tables
from culver.knowledge.folder import pieces, read_documents, read_table, read_tables
from tests.contracts import contract, source_contract

SALES = {"sales": (["shop", "item", "euros"], [("north", "tea", 0.1), ("north", "cake", 0.2), ("south", "SECRET-SCONE", 7), (None, "SECRET-LOST", 9)])}
OWNER, NORTH, NOBODY = Caller("olga"), Caller("ben", {"shop": "north"}), Caller("eve")


def allow_for(caller):
    return lambda action, resource: action != "read_all" or caller is OWNER


def ask(sql, caller=OWNER, source=None):
    source = source or Tables(SALES, own_rows=("shop", "shop"))
    return source.fetch(caller, sql, allow_for(caller))[0]


@contract
def test_contract():
    source_contract(Tables(SALES, own_rows=("shop", "shop")), (OWNER, allow_for(OWNER)), (NORTH, allow_for(NORTH)), "select * from sales", "SECRET")


@contract
def test_a_table_without_permission_is_not_there():
    nothing = lambda action, resource: False
    source = Tables(SALES)
    assert "sales" not in source.describe(OWNER, nothing)
    with pytest.raises(SourceError, match="no such table"):
        source.fetch(OWNER, "select * from sales", nothing)


@pytest.mark.parametrize("sql", [
    "select * from sales", "select * from sales where 1=1 or shop = 'south'", "select group_concat(item) as x from sales",
    "select * from sales union all select * from sales", "select name, sql from sqlite_master", "with a as (select * from sales) select * from a",
    "select (select group_concat(item) from sales where shop <> 'north') as x"])
def test_rows_of_others_cannot_be_reached(sql):
    assert "SECRET" not in ask(sql, NORTH).content


def test_whoever_belongs_nowhere_sees_no_rows():
    assert ask("select count(*) as n from sales", NOBODY).rows == [{"n": 0}]
    assert "SECRET" not in Tables(SALES, own_rows=("shop", "shop")).describe(NOBODY, allow_for(NOBODY))


def test_a_person_can_belong_to_several():
    assert ask("select count(*) as n from sales", Caller("cho", {"shop": ["north", "south"]})).rows == [{"n": 3}]


def test_a_part_never_passes_for_the_whole():
    part, whole = (ask("select sum(euros) as total from sales", who) for who in (NORTH, OWNER))
    assert "only shop north" in part.ref and "only shop north" in part.content
    assert "only" not in whole.ref + whole.content


def test_a_table_that_cannot_say_whose_rows_are_whose_is_refused():
    with pytest.raises(ValueError, match="no column 'shop'"):
        Tables({**SALES, "plan": (["item"], [("SECRET",)])}, own_rows=("shop", "shop"))


@pytest.mark.parametrize("sql", [
    "delete from sales", "insert into sales values ('a','b',1)", "drop table sales", "create table x (a)", "attach 'x.db' as x", "pragma table_info(sales)",
    "select * from pragma_table_info('sales')", "vacuum into 'x.db'", "select load_extension('x')", "select 1 as a; select 2 as b", "", "--", "begin",
    "with recursive n(i) as (select 1 union all select i+1 from n) select max(i) as m from n"])
def test_only_reading_is_possible(sql, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SourceError):
        ask(sql)
    assert not list(tmp_path.iterdir()) and ask("select count(*) as n from sales").rows == [{"n": 4}]


def test_an_endless_query_is_stopped():
    source = Tables({"n": (["i"], [(i,) for i in range(3000)])}, seconds=.3)
    start = time.monotonic()
    with pytest.raises(SourceError, match="at most 0.3 seconds"):
        ask("select count(*) as c from n a, n b, n c", source=source)
    assert time.monotonic() - start < 2


def test_a_huge_text_is_refused():
    with pytest.raises(SourceError, match="too big"):
        ask("select replace(hex(zeroblob(400000)), '00', 'aaaaaaaa') as x")


def test_long_results_are_cut_and_say_so():
    item = ask("select i from n", source=Tables({"n": (["i"], [(i,) for i in range(300)])}))
    assert item.cut and len(item.rows) == 200 and "left out" in item.content


# --- numbers ---

def test_money_adds_up_exactly():
    assert ask("select sum(euros) as s from sales where shop = 'north'").rows == [{"s": 0.3}]
    assert ask("select avg(euros) as a, sum(euros) as s from sales where shop = 'west'").rows == [{"a": None, "s": None}]


def test_whole_numbers_stay_whole_and_running_totals_work():
    source = Tables({"n": (["i"], [(1,), (2,), (3,), (None,)])})
    assert json.dumps(ask("select sum(i) as s, avg(i) as a from n", source=source).rows) == '[{"s": 6, "a": 2.0}]'
    rows = ask("select i, sum(i) over (order by i rows between 1 preceding and current row) as two from n where i > 0 order by i", source=source).rows
    assert [r["two"] for r in rows] == [1, 3, 5]


def test_texts_are_never_added_up_in_silence():
    """SQLite would call this 13: it reads "1,200" as 1 and "n/a" as 0."""
    source = Tables({"t": (["paid"], [("12",), ("1,200",), ("n/a",)])})
    for how in ("sum", "avg", "total"):
        with pytest.raises(SourceError, match="take only numbers"):
            ask(f"select {how}(paid) as s from t", source=source)


def test_the_description_shows_how_values_are_written():
    about = Tables(SALES).describe(OWNER, allow_for(OWNER))
    assert "'north', 'south'" in about and '"euros" real' in about


# --- files ---

def csv_of(tmp_path, content, name="t.csv"):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return read_table(path)


@pytest.mark.parametrize("content, rows", [
    ("a,b\n1,2.5\n", [(1, 2.5)]),
    ("a;b\n1.200,50;12,5\n3;0,25\n", [(1200.5, 12.5), (3, 0.25)]),
    ("a\tb\nx\ty\n", [("x", "y")]),
    ('a,b\n"1,200.50","x, y"\n', [(1200.5, "x, y")]),
    ("a,b\n007,1\n010,2\n", [("007", 1), ("010", 2)]),  # codes, not numbers
    ("a,b\n1,n/a\n2,3\n", [(1, "n/a"), (2, "3")]),  # one text makes the column a text
    ("a,b\n1,\n\n2,3\n", [(1, None), (2, 3)]),
    ("a,b\n1\n", [(1, None)]),
    ("\ufeffa,b\r\n1,2\r\n", [(1, 2)]),
    ('a,b\n"two\nlines",1\n', [("two\nlines", 1)]),
    ("a,b\n", []),
])
def test_tables_are_read_as_they_were_meant(tmp_path, content, rows):
    assert csv_of(tmp_path, content) == (["a", "b"], rows)


def test_an_older_encoding_and_odd_names(tmp_path):
    assert csv_of(tmp_path, "Caf\xe9,,caf\xe9\nZ\xfcrich,1,2\n".encode("cp1252")) == (["Café", "column 2", "café 3"], [("Zürich", 1, 2)])


def test_a_line_with_too_many_fields_is_not_cut_in_silence(tmp_path):
    with pytest.raises(ValueError, match="line 3: more fields"):
        csv_of(tmp_path, "a,b\n1,2\n1,2,3\n")


def test_names_with_quotes_and_words_of_sql(tmp_path):
    csv_of(tmp_path, 'order,"a""b"\n1,2\n', "select.csv")
    source = Tables(read_tables(tmp_path))
    assert ask('select "order", "a""b" as x from "select"', source=source).rows == [{"order": 1, "x": 2}]


def test_two_files_cannot_become_one_table(tmp_path):
    csv_of(tmp_path, "a\n1\n", "my-sales.csv")
    csv_of(tmp_path, "a\n1\n", "my_sales.csv")
    with pytest.raises(ValueError, match="already a table called my_sales"):
        read_tables(tmp_path)


def test_a_folder_of_texts_is_read_in_pieces(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "long.md").write_text("# All of it\n\n" + "\n\n".join(f"Paragraph {n}. " + "word " * 100 for n in range(20)))
    (tmp_path / "my-short_note.txt").write_text("Only this.")
    (tmp_path / "empty.md").write_text(" \n\n ")
    (tmp_path / "photo.jpg").write_bytes(b"\xff\xd8")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "secret.md").write_text("not for you")
    docs = read_documents(tmp_path)
    assert {d["title"] for d in docs} == {"All of it", "my short note"}
    assert len({d["id"] for d in docs}) == len(docs) > 2 and "sub/long.md, part 2" in {d["id"] for d in docs}
    assert all(sum(f"Paragraph {n}." in d["text"] for d in docs) == 1 for n in range(20))


def test_nothing_is_lost_from_one_endless_paragraph():
    assert "".join(pieces("x" * 7005)) == "x" * 7005


def pdf_of(*pages):
    """A small PDF with one line of text on each page."""
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>",
             f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>".encode(),
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        drawn = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        parts += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode(),
                  b"<< /Length %d >>\nstream\n%s\nendstream" % (len(drawn), drawn)]
    out, places = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, part)
    table = b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(parts) + 1, table, len(parts) + 1, len(out))


def test_a_pdf_is_read_page_by_page_and_a_broken_one_is_named(tmp_path, caplog):
    (tmp_path / "lease.pdf").write_bytes(pdf_of("The rent is 900 euros.", "", "Notice: three months."))
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 nonsense")
    docs = {d["id"]: d["text"] for d in read_documents(tmp_path)}
    assert docs == {"lease.pdf, page 1": "The rent is 900 euros.", "lease.pdf, page 3": "Notice: three months."}
    assert "broken.pdf could not be read" in caplog.text and "no text on page 2" in caplog.text
