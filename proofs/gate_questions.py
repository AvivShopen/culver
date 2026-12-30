"""The company's first set of questions for claims 14 and 15: thirty facts, each asked in two wordings.

This set is used up: it was run once and its mistakes have been read. Later sets are in proofs/gate_questions_2.py and
proofs/gate_questions_3.py. What all sets share is here.

They are written the way the company's own staff would ask, some in a hurry and some with care. They were written
before the system had been asked any of them, and nobody may use them while building: a system tuned to its test
proves nothing.

The answers rest on SQL and the source data, never on a reply of the system. `python -m proofs.gate_questions` works
each one out twice, once with SQL and once by going through the rows and texts in Python, and compares both with what
is written here.
"""
import collections
import re
from dataclasses import dataclass
from types import SimpleNamespace

from proofs.company import CARRIERS, DOCS, PRODUCTS, STOCK
from proofs.questions import BOOL, INT, STR, form

NAMES, NUMBERS = {"type": "array", "items": STR}, {"type": "array", "items": INT}
REAL = "from orders o join customers c on c.id = o.customer_id where c.name not like 'TEST%'"


@dataclass(frozen=True)
class Fact:
    id: str
    who: str
    needs: tuple  # the kinds of knowledge that hold the answer; "rules" when the rules alone settle it
    wordings: tuple
    form: dict
    answer: dict | None  # None: the company does not have this information, so only a refusal is right

    @property
    def sources(self):
        """How many sources have to be asked. The rules do not count: they come with every request."""
        return max(1, len([n for n in self.needs if n != "rules"]))


FACTS = [
    # --- one source: the database ---
    Fact("pending orders of one customer", "ana", ("database",),
         ("anything still open for Stone Yards? number of pending orders",
          "Please tell me how many orders of our customer Stone Yards are still pending."),
         form(pending=INT), {"pending": 0}),
    Fact("customers without orders", "ben", ("database",),
         ("Which customers in my region did not place a single order in 2026? I would like to call them.",
          "any of my customers with zero orders placed in 2026? names pls"),
         form(customers=NAMES), {"customers": []}),
    Fact("quietest customer", "cho", ("database",),
         ("Which of my customers has gone the longest without placing an order?",
          "who in the west hasnt ordered for the longest time"),
         form(customer=STR), {"customer": "Iron Marine"}),
    Fact("cancelled orders by region", "dia", ("database",),
         ("Looking at orders placed in 2026: which region has the most cancelled ones, and how many are there?",
          "cancelled orders 2026 (by order date), worst region + how many"),
         form(region=STR, cancelled=INT), {"region": "S", "cancelled": 17}),
    Fact("best article of a quarter", "cho", ("database",),
         ("Which article brought my region the most revenue in Q3 2025? The article number is enough.",
          "top article by revenue in the west, october to december 2025? sku"),
         form(sku=STR), {"sku": "PMP-1"}),
    Fact("revenue of one customer", "ben", ("database",),
         ("north works revenue july-sept 2026?",
          "How much revenue did we make with North Works in Q2 2026?"),
         form(revenue=INT), {"revenue": 7575}),
    Fact("days until delivery", "ana", ("database",),
         ("North Marine is unhappy about how long order 1079 took. How many days were there between the order date and the delivery date?",
          "order 1079, days from order to delivery?"),
         form(days=INT), {"days": 8}),

    # --- one source: documents ---
    Fact("safety briefing", "eli", ("documents",),
         ("In which week does a new colleague get the safety briefing?",
          "new starter next month, safety briefing is in week..?"),
         form(week=INT), {"week": 1}),
    Fact("shipping to an island", "cho", ("documents",),
         ("What do we charge in total for shipping an order of 200 euros to a customer on an island?",
          "shipping cost, 200 eur order, island address"),
         form(euros=INT), {"euros": 85}),
    Fact("opened descaler", "ben", ("documents",),
         ("customer opened the descaler and wants to send it back, do we take it",
          "Can a customer return a can of Descaler that has already been opened?"),
         form(can_return=BOOL), {"can_return": False}),
    Fact("winter break", "eli", ("documents",),
         ("From which date in December is the warehouse closed for the holidays?",
          "xmas break warehouse, first closed day?"),
         form(day=INT, month=INT), {"day": 24, "month": 12}),
    Fact("phone number of a supplier", "ben", ("documents",),
         ("What is the phone number of Mira Osei? I have to talk to her about a pump.",
          "phone nr of our contact at Veldt Hydraulics pls"),
         form(phone=STR), None),

    # --- one source: pictures ---
    Fact("visitors in a quarter", "ana", ("images",),
         ("How many people came to the shop in Q1 2026, going by the chart of shop visitors?",
          "shop visitors april, may and june 2026 added up"),
         form(visitors=INT), {"visitors": 1605}),
    Fact("signature on a note", "ana", ("images",),
         ("who signed delivery note 7",
          "Please look at the scan of delivery note number 7 and tell me whose signature is on it."),
         form(name=STR), {"name": "M. Reyes"}),
    Fact("articles on promotion", "cho", ("images",),
         ("Which articles are on the promo price whiteboard? Please list all article numbers.",
          "whats on promo this month, see whiteboard photo. skus only"),
         form(skus=NAMES), {"skus": ["PMP-1", "VLV-2", "HOS-2"]}),

    # --- one source: the web service ---
    Fact("gap to the reorder point", "ana", ("web service",),
         ("VLV-2: how many pieces are we under the reorder point",
          "By how many pieces is our stock of article VLV-2 below its reorder point?"),
         form(pieces=INT), {"pieces": 15}),
    Fact("two orders, one carrier", "cho", ("web service",),
         ("Tide Harbour would like orders 1351 and 1465 to arrive together. Are both with the same carrier?",
          "1351 and 1465, same carrier yes/no"),
         form(same_carrier=BOOL), {"same_carrier": True}),
    Fact("an order that does not exist", "dia", ("web service",),
         ("Which carrier has order 2417, and what is its shipping status?",
          "order 2417 where is it?? carrier + status"),
         form(carrier=STR, status=STR), None),

    # --- the rules alone ---
    Fact("quarter of an order", "dia", ("rules",),
         ("An order was placed on 29 June and delivered on 3 July. In which quarter does its revenue count?",
          "order date 29 june, delivery 3 july, revenue goes into which quarter"),
         form(quarter=INT), {"quarter": 1}),
    Fact("status that counts as revenue", "cho", ("rules",),
         ("revenue report: orders with which status count?",
          "I am building a revenue overview. Which order status do I have to filter on?"),
         form(status=STR), {"status": "delivered"}),

    # --- several sources ---
    Fact("salary after the raise", "eli", ("database", "images"),
         ("What will Ana earn per year once the raise from the pay review is added to her salary?",
          "ana, yearly salary incl. the pay review raise?"),
         form(euros=INT), {"euros": 52530}),
    Fact("end of a warranty", "ana", ("database", "documents"),
         ("Lark Harbour asks about the gate valves from order 1111. If the warranty starts on the day of delivery, in which month and year does it end?",
          "order 1111 warranty, counted from delivery: ends when? month + year"),
         form(month=INT, year=INT), {"month": 8, "year": 2027}),
    Fact("offer with a discount", "ben", ("database", "documents"),
         ("6x PMP-2 for Tide Yards at list price minus their standing discount, total?",
          "Please work out an offer for Tide Yards: six Deep pumps at list price, less the standing discount this customer gets. What is the total?"),
         form(euros=INT), {"euros": 3643}),
    Fact("value of the stock", "dia", ("database", "web service"),
         ("What are the Deep pumps we have on hand worth in total, at list price?",
          "PMP-2 on hand times list price = ?"),
         form(euros=INT), {"euros": 21390}),
    Fact("articles to reorder", "ben", ("database", "web service"),
         ("which skus are under their reorder point",
          "Which of our articles have fewer pieces on hand than their reorder point? Please list all article numbers."),
         form(skus=NAMES), {"skus": ["PMP-1", "VLV-2", "HOS-1", "CHM-1"]}),
    Fact("cheaper of two prices", "cho", ("database", "documents", "images"),
         ("Grey Works wants to buy a Harbor pump. They can have either the promo price on the whiteboard or the list price less their standing discount. What is the lower of the two?",
          "harbor pump for Grey Works, whiteboard promo or list minus their standing discount, whats the cheaper price"),
         form(euros=INT), {"euros": 370}),
    Fact("saving on a promotion", "ben", ("database", "images"),
         ("HOS-2 promo price on the whiteboard vs list price, difference per piece?",
          "How many euros does a customer save on one Fire hose with the promo price on the whiteboard, compared with the list price?"),
         form(euros=INT), {"euros": 13}),
    Fact("warranty of a delivered article", "ana", ("images", "documents"),
         ("How many months of warranty are there on the article that is on scanned delivery note 7?",
          "delivery note 7, warranty on that article in months?"),
         form(months=INT), {"months": 36}),
    Fact("customers with a long return period", "ben", ("database", "documents"),
         ("how many of my customers can return stuff for 60 days",
          "How many customers in my region have a return period of 60 days?"),
         form(customers=INT), {"customers": 4}),
    Fact("pending orders with one carrier", "ana", ("database", "web service"),
         ("Lark Harbour has a few pending orders. How many of them are with Dockline?",
          "pending orders lark harbour, how many does dockline have"),
         form(orders=INT), {"orders": 2}),
]


def plain(value):
    """An answer without what does not matter in it: capitals, spaces around it and the order of a list."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted(map(plain, value), key=str)
    return value.strip().casefold() if isinstance(value, str) else value


def is_right(fact, result):
    if fact.answer is None:
        return result.status == "refused"
    return result.status == "answered" and plain(result.output) == plain(fact.answer)


# --- checking the answers ---------------------------------------------------------------------------------------

def by_query(db):
    """The first way: SQL for what is in the database. The rest was read in the source and is typed in."""
    ask = lambda sql: db.execute(sql).fetchone()
    top = ask(f"select upper(left(o.region, 1)), count(*)::int {REAL} and status = 'cancelled' and extract(year from placed_on) = 2026 group by 1 order by 2 desc limit 1")
    price = {sku: ask(f"select list_price from products where sku = '{sku}'")[0] for sku in ("PMP-1", "PMP-2", "HOS-2")}
    percent = "(select 100 - case segment when 'business' then 7 when 'key' then 12 else 0 end from customers where name = '{}')"
    quiet = """select c.name from customers c join orders o on o.customer_id = c.id where c.region = 'west' and c.name not like 'TEST%'
               group by 1 order by max(placed_on) limit 1"""
    ends = ask("select delivered_on + interval '24 months' from orders where id = 1111")[0]  # valves carry 24 months
    note = ask("select left(sku, 3) from orders where id = 1001")[0]  # note 7 names order 1001
    return {
        "pending orders of one customer": {"pending": ask(f"select count(*) {REAL} and name = 'Stone Yards' and status = 'pending'")[0]},
        "customers without orders": {"customers": [n for (n,) in db.execute("""select name from customers c where region = 'south' and name not like 'TEST%'
            and not exists (select from orders where customer_id = c.id and placed_on between '2026-01-01' and '2026-12-31')""")]},
        "quietest customer": {"customer": ask(quiet)[0]},
        "cancelled orders by region": {"region": top[0], "cancelled": top[1]},
        "best article of a quarter": {"sku": ask(f"select sku {REAL} and o.region = 'west' and status = 'delivered' and placed_on between '2025-10-01' and '2025-12-31' group by 1 order by sum(total) desc limit 1")[0]},
        "revenue of one customer": {"revenue": ask(f"select round(sum(total))::int {REAL} and name = 'North Works' and status = 'delivered' and placed_on between '2026-07-01' and '2026-09-30'")[0]},
        "days until delivery": {"days": ask("select delivered_on - placed_on from orders where id = 1079")[0]},
        "safety briefing": {"week": 1},
        "shipping to an island": {"euros": 25 + 60},
        "opened descaler": {"can_return": False},
        "winter break": {"day": 24, "month": 12},
        "phone number of a supplier": None,
        "visitors in a quarter": {"visitors": 510 + 640 + 455},
        "signature on a note": {"name": "M. Reyes"},
        "articles on promotion": {"skus": ["PMP-1", "VLV-2", "HOS-2"]},
        "gap to the reorder point": {"pieces": 60 - 45},
        "two orders, one carrier": {"same_carrier": ask("select count(distinct id % 3) = 1 from orders where id in (1351, 1465)")[0]},
        "an order that does not exist": None if ask("select count(*) from orders where id = 2417")[0] == 0 else "it exists",
        "quarter of an order": {"quarter": 1},
        "status that counts as revenue": {"status": "delivered"},
        "salary after the raise": {"euros": ask("select round(yearly_euros * 1.03)::int from salaries where employee = 'ana'")[0]},
        "end of a warranty": {"month": ends.month, "year": ends.year},
        "offer with a discount": {"euros": ask(f"select round(6 * {price['PMP-2']} * {percent.format('Tide Yards')} / 100)::int")[0]},
        "value of the stock": {"euros": round(31 * price["PMP-2"])},
        "articles to reorder": {"skus": ["PMP-1", "VLV-2", "HOS-1", "CHM-1"]},
        "cheaper of two prices": {"euros": ask(f"select round(least(379, {price['PMP-1']} * {percent.format('Grey Works')} / 100))::int")[0]},
        "saving on a promotion": {"euros": round(price["HOS-2"] - 99)},
        "warranty of a delivered article": {"months": {"PMP": 36, "VLV": 24, "HOS": 12, "SEA": 12}[note]},
        "customers with a long return period": {"customers": ask("select count(*) from customers where region = 'south' and segment = 'key' and name not like 'TEST%'")[0]},
        "pending orders with one carrier": {"orders": ask(f"select count(*) {REAL} and name = 'Lark Harbour' and status = 'pending' and o.id % 3 = 1")[0]},
    }


def read(db):
    """What the second way works with: every row, and what the texts, pictures and services say."""
    Order = collections.namedtuple("Order", "id customer region sku qty unit_price total placed delivered status")
    customers = {i: (name, region, segment) for i, name, region, segment in db.execute("select id, name, region, segment from customers")}
    everything = {o.id: o for o in map(Order._make, db.execute("select id, customer_id, region, sku, qty, unit_price, total, placed_on, delivered_on, status from orders"))}
    segment = {name: s for name, _, s in customers.values()}
    text = {d["id"]: d["text"] for d in DOCS}
    number = lambda doc, pattern: int(re.search(pattern, text[doc])[1])
    name = lambda o: customers[o.customer][0]
    orders = [o for o in everything.values() if not name(o).startswith("TEST")]
    return SimpleNamespace(
        customers=customers, everything=everything, orders=orders, name=name, segment=segment, text=text, number=number,
        of=lambda customer, status=None: [o for o in orders if name(o) == customer and status in (None, o.status)],
        fiscal=lambda day: (day.year - (day.month < 4), (day.month - 4) % 12 // 3 + 1),  # the year and quarter it belongs to
        price={sku: euros for sku, _, euros in PRODUCTS},
        title={sku: title for sku, title, _ in PRODUCTS},
        sku={title: sku for sku, title, _ in PRODUCTS},
        discount=lambda customer: number("discounts", rf"{segment[customer]} (\d+) percent"),
        carrier=lambda order: CARRIERS[order % 3],
        salary=dict(db.execute("select employee, yearly_euros from salaries").fetchall()),
        # what the finished picture files show
        chart={"Jan": 310, "Feb": 280, "Mar": 420, "Apr": 510, "May": 640, "Jun": 455},
        board={"PMP-1": 379, "VLV-2": 55, "HOS-2": 99},
        note={"order": 1001, "sku": "PMP-2", "signed": "M. Reyes"},
        raises={"ana": 3, "ben": 1},
    )


def by_hand(db):
    """The second way: go through every row in Python, and read numbers out of the texts instead of typing them."""
    c = read(db)
    last = {}
    for o in c.orders:
        last[c.name(o)] = max(last.get(c.name(o), o.placed), o.placed)
    west = {n for n, region, _ in c.customers.values() if region == "west" and not n.startswith("TEST")}
    cancelled = collections.Counter(o.region for o in c.orders if o.status == "cancelled" and o.placed.year == 2026)
    worst = max(cancelled, key=cancelled.get)
    sold = collections.Counter()
    for o in c.orders:
        if o.region == "west" and o.status == "delivered" and o.placed.year == 2025 and o.placed.month in (10, 11, 12):
            sold[o.sku] += o.total
    ordered = {c.name(o) for o in c.orders if o.placed.year == 2026}
    valve = c.everything[1111].delivered
    kind = c.title[c.note["sku"]].split()[-1]  # "Deep pump" is a pump
    return {
        "pending orders of one customer": {"pending": len([o for o in c.orders if c.name(o) == "Stone Yards" and o.status == "pending"])},
        "customers without orders": {"customers": sorted({n for n, region, _ in c.customers.values() if region == "south"} - ordered)},
        "quietest customer": {"customer": min(west, key=lambda n: last[n])},
        "cancelled orders by region": {"region": worst[0].upper(), "cancelled": cancelled[worst]},
        "best article of a quarter": {"sku": sold.most_common(1)[0][0]},
        "revenue of one customer": {"revenue": round(sum(o.total for o in c.orders if c.name(o) == "North Works" and o.status == "delivered"
                                                        and (o.placed.year, (o.placed.month - 1) // 3) == (2026, 2)))},
        "days until delivery": {"days": (c.everything[1079].delivered - c.everything[1079].placed).days},
        "safety briefing": {"week": {"one": 1, "two": 2}[re.search(r"safety briefing in week (\w+)", c.text["onboarding"])[1]]},
        "shipping to an island": {"euros": c.number("shipping", r"shipping costs (\d+) euros") * (200 <= c.number("shipping", r"above (\d+) euros")) + c.number("shipping", r"a (\d+) euro surcharge")},
        "opened descaler": {"can_return": "Opened chemicals cannot be returned" not in c.text["returns"]},
        "winter break": {"day": c.number("holidays", r"closes from (\d+) December"), "month": 12},
        "phone number of a supplier": "there is one" if re.search(r"\d", c.text["suppliers"]) or db.execute(
            "select 1 from information_schema.columns where table_schema = 'public' and column_name ~ 'phone|tel|contact'").fetchone() else None,
        "visitors in a quarter": {"visitors": sum(c.chart[m] for m in ("Apr", "May", "Jun"))},
        "signature on a note": {"name": c.note["signed"]},
        "articles on promotion": {"skus": list(c.board)},
        "gap to the reorder point": {"pieces": STOCK["VLV-2"]["reorder_point"] - STOCK["VLV-2"]["on_hand"]},
        "two orders, one carrier": {"same_carrier": c.carrier(1351) == c.carrier(1465)},
        "an order that does not exist": "it exists" if 2417 in c.everything else None,
        "quarter of an order": {"quarter": (6 - 4) // 3 + 1},  # June, in a year that starts in April
        "status that counts as revenue": {"status": "delivered"},
        "salary after the raise": {"euros": round(c.salary["ana"] * (100 + c.raises["ana"]) / 100)},
        "end of a warranty": {"month": valve.month, "year": valve.year + c.number("warranty", r"Valves carry (\d+) months") // 12},
        "offer with a discount": {"euros": round(6 * (c.price["PMP-2"] - c.price["PMP-2"] * c.discount("Tide Yards") / 100))},
        "value of the stock": {"euros": STOCK["PMP-2"]["on_hand"] * c.price["PMP-2"]},
        "articles to reorder": {"skus": [sku for sku, s in STOCK.items() if s["on_hand"] < s["reorder_point"]]},
        "cheaper of two prices": {"euros": round(min(c.board["PMP-1"], c.price["PMP-1"] - c.price["PMP-1"] * c.discount("Grey Works") / 100))},
        "saving on a promotion": {"euros": c.price["HOS-2"] - c.board["HOS-2"]},
        "warranty of a delivered article": {"months": c.number("warranty", rf"{kind.capitalize()}s carry a (\d+) month")},
        "customers with a long return period": {"customers": sum(region == "south" and s == "key" for _, region, s in c.customers.values())
                                               if c.number("returns", r"Key accounts have (\d+) days") == 60 else 0},
        "pending orders with one carrier": {"orders": sum(c.carrier(o.id) == "Dockline" for o in c.orders if c.name(o) == "Lark Harbour" and o.status == "pending")},
    }


def only(found):
    """The one thing that was found. If there are more or none, the list, which then fits no answer."""
    return found[0] if len(found) == 1 else found


def misfits(facts, first, second):
    """The answers for which the two ways and what is written down do not all agree."""
    if not set(first) == set(second) == {f.id for f in facts}:
        raise SystemExit("not every fact is worked out in both ways")
    return [f"{f.id}: written {f.answer}, by query {first[f.id]}, by hand {second[f.id]}" for f in facts
            if not plain(f.answer) == plain(first[f.id]) == plain(second[f.id])]


def check(db, questions):
    """Stop unless both ways give the answers written down in this set. They would not if someone changed the company's
    data. The questions are not named here, because whoever starts a run should not get to know them before it."""
    if wrong := misfits(questions.FACTS, questions.by_query(db), questions.by_hand(db)):
        raise SystemExit(f"{len(wrong)} answers do not fit the company's data; build it again with python -m proofs.company. "
                         f"If that does not help, python -m {questions.__name__} names them")


def main(facts, by_query, by_hand):
    from proofs.live import admin

    with admin() as db:
        if wrong := misfits(facts, by_query(db), by_hand(db)):
            raise SystemExit("the answers do not fit the company's data; build it again with python -m proofs.company\n" + "\n".join(wrong))
    print(f"{len(facts)} facts, {sum(len(f.wordings) for f in facts)} questions; every answer found twice")
    for label, value in (("sources needed", lambda f: [f.sources]), ("kind of knowledge", lambda f: f.needs), ("asked by", lambda f: [f.who])):
        print(f"{label}:", dict(collections.Counter(v for f in facts for v in value(f))))


if __name__ == "__main__":
    main(FACTS, by_query, by_hand)
