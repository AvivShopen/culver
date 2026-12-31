"""The database of an invented shop. Every start makes it anew, with dates counted back from today."""
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

FILE = Path(__file__).with_name("shop.db")

TABLES = """
create table orders (id integer primary key, customer text, item text, euros real, on_sale text, sent text, delivered text);
create table refund_requests (id integer primary key, order_id integer, asked text, message text, decision text, reason text, paid text);
"""
# customer, item, euros, on sale, sent and delivered as days before today, and what they write, if they want their money back
ORDERS = [
    ("Mia", "Set of four mugs", 24.0, "no", 14, 12, "I already have too many. They are still in the box."),
    ("Jonas", "Desk lamp", 59.0, "no", 50, 47, "It does not go with my room after all."),
    ("Aisha", "Teapot", 38.0, "no", 97, 94, "The handle came off while I was pouring tea."),
    ("Leo", "In-ear earphones", 45.0, "no", 8, 6, "I tried them for a day and do not like the sound."),
    ("Sofia", "Rain jacket", 35.0, "yes", 11, 9, "Too small for me."),
    ("Noah", "Coffee machine", 289.0, "no", 6, 4, "We changed our minds. It has not been opened."),
    ("Emma", "Wool blanket", 42.0, "no", 19, None, "It never arrived!"),
    ("Ravi", "Backpack, green", 65.0, "no", 22, 20, "I ordered the green one and got a blue one."),
    ("Mia", "Picture frame", 18.0, "no", 5, 3, None),
    ("Leo", "Bread knife", 31.0, "yes", 40, 38, None),
    ("Emma", "Board game", 27.0, "no", 70, 66, None),
]


def ago(days):
    return None if days is None else (datetime.now(UTC).date() - timedelta(days)).isoformat()


def run(sql, *values):
    with closing(sqlite3.connect(FILE)) as db, db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, values)]


def fresh():
    FILE.unlink(missing_ok=True)
    with closing(sqlite3.connect(FILE)) as db:
        db.executescript(TABLES)
    for number, (customer, item, euros, on_sale, sent, delivered, message) in enumerate(ORDERS, 1001):
        run("insert into orders values (?, ?, ?, ?, ?, ?, ?)", number, customer, item, euros, on_sale, ago(sent), ago(delivered))
        if message:
            add(number, message)


def add(order_id, message):
    return run("insert into refund_requests (order_id, asked, message) values (?, ?, ?) returning id", order_id, ago(0), message)[0]["id"]


def save(request_id, decision, reason=""):
    run("update refund_requests set decision = ?, reason = ? where id = ? and paid is null", decision, reason, request_id)


def pay():
    run("update refund_requests set paid = ? where decision = 'refund' and paid is null", ago(0))


def waiting():
    return [r["id"] for r in run("select id from refund_requests where decision is null")]


def everything():
    requests = "select r.*, o.customer, o.item, o.euros from refund_requests r join orders o on o.id = r.order_id order by r.id"
    return {"requests": run(requests), "orders": run("select * from orders where id not in (select order_id from refund_requests)")}
