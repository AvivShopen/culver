"""The company's second set of questions for claims 14 and 15: thirty new facts, each asked in two wordings.

If you work on the product, do not read on: this set only proves something as long as nobody who builds knows it. It
was written after the first set had been run once, without a look at what went wrong there, and no system had been
asked any of it.

It has the mix of the first set: as many facts per kind of knowledge, per person and per combination of the two, as
many that only a refusal answers, and one hurried and one careful wording for each. No fact of the first set or of
proofs/questions.py comes back.

`python -m proofs.gate_questions_2` works out every answer twice, as for the first set. After a change to the company's
data it names the facts whose answers no longer fit.
"""
import collections
import datetime as dt
import re

from proofs.company import RULES, STOCK
from proofs.gate_questions import NAMES, Fact, main, read
from proofs.questions import BOOL, INT, STR, form

NUMBERS = {"type": "array", "items": INT}

FACTS = [
    # --- one source: the database ---
    Fact("orders for an article never bought", "ana", ("database",),
         ("Has Stone Harbour ever ordered Fire hoses from us? Please give me the number of orders.",
          "stone harbour + fire hose, how many orders ever"),
         form(orders=INT), {"orders": 0}),
    Fact("latest order of a customer", "ana", ("database",),
         ("most recent order placed by Tide Works: which sku, how many pieces",
          "Which article did Tide Works take in the order they placed most recently, and how many pieces of it?"),
         form(sku=STR, pieces=INT), {"sku": "SEA-1", "pieces": 19}),
    Fact("very large orders", "ben", ("database",),
         ("Did any single order placed in my region in 2026 come to more than 20,000 euros? Please list the order numbers.",
          "orders over 20k euros in the south, placed 2026? order numbers pls"),
         form(orders=NUMBERS), {"orders": []}),
    Fact("revenue with one article", "ben", ("database",),
         ("How much revenue did Fire hoses bring in my region in Q2 2025?",
          "fire hose revenue south, july-sept 2025?"),
         form(revenue=INT), {"revenue": 9089}),
    Fact("most pending orders", "cho", ("database",),
         ("who in the west has the most pending orders",
          "Which of my customers has the highest number of pending orders at the moment?"),
         form(customer=STR), {"customer": "Oak Marine"}),
    Fact("best buyer of an article", "cho", ("database",),
         ("Which of my customers has bought the most pieces of Suction hose so far, counting only delivered orders?",
          "HOS-1, delivered orders only: which customer in the west took the most pieces"),
         form(customer=STR), {"customer": "Fen Farm"}),
    Fact("busiest region of a quarter", "dia", ("database",),
         ("In which region were the most orders placed in Q1 2025, and how many were there? Please count orders of every status.",
          "april-june 2025, region with most orders placed (any status) + how many"),
         form(region=STR, orders=INT), {"region": "S", "orders": 44}),

    # --- one source: documents ---
    Fact("closing day in spring", "eli", ("documents",),
         ("Apart from the winter break, the warehouse has one more closing day in the year. Which date is it?",
          "warehouse closed which day in spring?"),
         form(day=INT, month=INT), {"day": 1, "month": 5}),
    Fact("lowest salary of a pay band", "eli", ("documents",),
         ("pay band C starts at how many euros",
          "What is the lowest yearly salary in pay band C?"),
         form(euros=INT), {"euros": 69000}),
    Fact("last day for a return", "cho", ("documents",),
         ("A business customer received a pump on 10 September and has not used it. What is the last day on which they can return it?",
          "unused pump, business customer, delivered 10 sept. last return day?"),
         form(day=INT, month=INT), {"day": 10, "month": 10}),
    Fact("a visitor in the warehouse", "ben", ("documents",),
         ("customer visiting tomorrow, can i walk him through aisle 4 of the warehouse",
          "A customer is coming to see our warehouse. Am I allowed to take them through aisle 4?"),
         form(allowed=BOOL), {"allowed": False}),
    Fact("supplier nobody wrote down", "ben", ("documents",),
         ("Which company supplies our valves? I have a question for them about the material.",
          "who do we buy our valves from? company name"),
         form(company=STR), None),

    # --- one source: pictures ---
    Fact("months with many visitors", "ana", ("images",),
         ("Going by the chart of shop visitors, in how many months of 2026 did more than 400 people come to the shop?",
          "visitors chart 2026, how many months over 400"),
         form(months=INT), {"months": 4}),
    Fact("order on a note", "ana", ("images",),
         ("delivery note 7 is for which order nr",
          "Please look at the scan of delivery note number 7. Which order number is written on it?"),
         form(order=INT), {"order": 1001}),
    Fact("cheap articles on promotion", "cho", ("images",),
         ("Which articles on the promo price whiteboard cost less than 100 euros? The article numbers are enough.",
          "promo whiteboard, everything under 100 euros, skus"),
         form(skus=NAMES), {"skus": ["VLV-2", "HOS-2"]}),

    # --- one source: the web service ---
    Fact("stock of two articles", "ana", ("web service",),
         ("How many pieces of VLV-1 and VLV-2 do we have on hand, both together?",
          "VLV-1 plus VLV-2 on hand = ?"),
         form(pieces=INT), {"pieces": 265}),
    Fact("two orders on their way", "cho", ("web service",),
         ("1012 and 1273, both in transit? yes/no",
          "Oak Marine is waiting for orders 1012 and 1273. Is the shipping status of both of them \"in transit\"?"),
         form(both_in_transit=BOOL), {"both_in_transit": True}),
    Fact("tracking number", "dia", ("web service",),
         ("The customer would like to follow the shipment of order 1674. What is its tracking number?",
          "tracking nr for order 1674 pls"),
         form(tracking_number=STR), None),

    # --- the rules alone ---
    Fact("revenue of two orders", "dia", ("rules",),
         ("Two delivered orders: one of 640.30 euros was placed on 30 September and arrived on 4 October, the other of 250.20 euros was placed on 1 October and arrived on 6 October. How much revenue do the two bring to Q2?",
          "640.30 eur ordered 30 sept, delivered 4 oct. 250.20 eur ordered 1 oct, delivered 6 oct. revenue in q2 from these two?"),
         form(revenue=INT), {"revenue": 640}),
    Fact("name of a region", "cho", ("rules",),
         ("region code for the west?",
          "I am filling in an overview. Which code do we use for the western region?"),
         form(code=STR), {"code": "W"}),

    # --- several sources ---
    Fact("worth of a raise", "eli", ("database", "images"),
         ("ben's raise from the pay review, how many euros per year",
          "How many euros more per year will Ben get with the raise from the pay review?"),
         form(euros=INT), {"euros": 495}),
    Fact("order with shipping", "ana", ("database", "documents"),
         ("Order 1550 went to an address on the mainland. How much does the customer pay for it, shipping included?",
          "order 1550 total incl. shipping? mainland address"),
         form(euros=INT), {"euros": 335}),
    Fact("euros saved by a discount", "ben", ("database", "documents"),
         ("North Yards wants 8 Gate valves. How many euros does their standing discount take off the list price in total?",
          "8x VLV-1 for North Yards, how much do they save in euros with their standing discount vs list price"),
         form(euros=INT), {"euros": 48}),
    Fact("selling down to the reorder point", "dia", ("database", "web service"),
         ("Suppose we sell Fire hoses at list price until our stock is down to the reorder point. How much money does that bring in?",
          "HOS-2: (on hand minus reorder point) times list price = ?"),
         form(euros=INT), {"euros": 5152}),
    Fact("articles in good supply", "ben", ("database", "web service"),
         ("Which of our articles have more than 50 pieces on hand? Please list all article numbers.",
          "all skus with over 50 on hand"),
         form(skus=NAMES), {"skus": ["VLV-1", "HOS-2", "SEA-1"]}),
    Fact("price match for an order", "cho", ("database", "documents", "images"),
         ("We promised Lark Marine a price match for order 1638, against the promo price on the whiteboard. How much do they get back altogether?",
          "price match order 1638, what they paid vs whiteboard promo. how much do we pay back altogether"),
         form(euros=INT), {"euros": 283}),
    Fact("pending orders on promotion", "ben", ("database", "images"),
         ("how many pending orders in the south are for articles on the promo whiteboard",
          "How many of the pending orders in my region are for an article that is on the promo price whiteboard?"),
         form(orders=INT), {"orders": 11}),
    Fact("longest warranty on promotion", "ana", ("images", "documents"),
         ("Of the articles on the promo price whiteboard, which one has the longest warranty? Please give me the article number.",
          "promo whiteboard: sku with the longest warranty?"),
         form(sku=STR), {"sku": "PMP-1"}),
    Fact("customers without a discount", "ben", ("database", "documents"),
         ("How many customers in my region get no standing discount at all?",
          "nr of my customers with 0 percent standing discount"),
         form(customers=INT), {"customers": 12}),
    Fact("the pending order of one carrier", "ana", ("database", "web service"),
         ("fen supply has a few pending orders, which one is with norpost? order nr",
          "One of the pending orders of Fen Supply is with Norpost. What is its order number?"),
         form(order=INT), {"order": 1319}),
]


# --- checking the answers ---------------------------------------------------------------------------------------

def by_query(db):
    """The first way: SQL for what is in the database. The rest was read in the source and is typed in."""
    real = "from orders o join customers c on c.id = o.customer_id where c.name not like 'TEST%'"
    ask = lambda sql: db.execute(sql).fetchone()
    column = lambda sql: [value for (value,) in db.execute(sql)]
    latest = ask(f"select sku, qty {real} and name = 'Tide Works' order by placed_on desc limit 1")
    busiest = ask(f"select upper(left(o.region, 1)), count(*)::int {real} and placed_on between '2025-04-01' and '2025-06-30' group by 1 order by 2 desc limit 1")
    last = ask("select date '2026-09-10' + 30")[0]  # business customers have 30 days
    return {
        "orders for an article never bought": {"orders": ask(f"select count(*) {real} and name = 'Stone Harbour' and sku = 'HOS-2'")[0]},
        "latest order of a customer": {"sku": latest[0], "pieces": latest[1]},
        "very large orders": {"orders": column(f"select o.id {real} and o.region = 'south' and total > 20000 and extract(year from placed_on) = 2026")},
        "revenue with one article": {"revenue": ask(f"select round(sum(total))::int {real} and o.region = 'south' and sku = 'HOS-2' and status = 'delivered' and placed_on between '2025-07-01' and '2025-09-30'")[0]},
        "most pending orders": {"customer": ask(f"select name {real} and o.region = 'west' and status = 'pending' group by 1 order by count(*) desc limit 1")[0]},
        "best buyer of an article": {"customer": ask(f"select name {real} and o.region = 'west' and status = 'delivered' and sku = 'HOS-1' group by 1 order by sum(qty) desc limit 1")[0]},
        "busiest region of a quarter": {"region": busiest[0], "orders": busiest[1]},
        "closing day in spring": {"day": 1, "month": 5},
        "lowest salary of a pay band": {"euros": 69000},
        "last day for a return": {"day": last.day, "month": last.month},
        "a visitor in the warehouse": {"allowed": False},
        "supplier nobody wrote down": None,
        "months with many visitors": {"months": 4},
        "order on a note": {"order": 1001},
        "cheap articles on promotion": {"skus": ["VLV-2", "HOS-2"]},
        "stock of two articles": {"pieces": 220 + 45},
        "two orders on their way": {"both_in_transit": ask("select count(*) = 2 from orders where id in (1012, 1273) and status = 'pending'")[0]},
        "tracking number": None,
        "revenue of two orders": {"revenue": 640},
        "name of a region": {"code": "W"},
        "worth of a raise": {"euros": ask("select round(yearly_euros * 0.01)::int from salaries where employee = 'ben'")[0]},
        "order with shipping": {"euros": ask("select round(total + case when total > 500 then 0 else 25 end)::int from orders where id = 1550")[0]},
        "euros saved by a discount": {"euros": ask("""select round(8 * list_price * case segment when 'business' then 7 when 'key' then 12 else 0 end / 100)::int
            from products, customers where sku = 'VLV-1' and customers.name = 'North Yards'""")[0]},
        "selling down to the reorder point": {"euros": ask("select round((71 - 25) * list_price)::int from products where sku = 'HOS-2'")[0]},
        "articles in good supply": {"skus": ["VLV-1", "HOS-2", "SEA-1"]},
        "price match for an order": {"euros": ask("select round(qty * (unit_price - 379) + 5)::int from orders where id = 1638 and sku = 'PMP-1'")[0]},
        "pending orders on promotion": {"orders": ask(f"select count(*) {real} and o.region = 'south' and status = 'pending' and sku in ('PMP-1', 'VLV-2', 'HOS-2')")[0]},
        "longest warranty on promotion": {"sku": "PMP-1"},
        "customers without a discount": {"customers": ask("select count(*) from customers where region = 'south' and segment = 'standard' and name not like 'TEST%'")[0]},
        "the pending order of one carrier": {"order": ask(f"select case when count(*) = 1 then min(o.id) end {real} and name = 'Fen Supply' and status = 'pending' and o.id % 3 = 2")[0]},
    }


def by_hand(db):
    """The second way: go through every row in Python, and read numbers out of the texts instead of typing them."""
    c = read(db)
    sku = {title: number for number, title in c.title.items()}
    of = lambda name, status=None: [o for o in c.orders if c.name(o) == name and status in (None, o.status)]
    fiscal = lambda day: (day.year - (day.month < 4), (day.month - 4) % 12 // 3 + 1)
    only = lambda found: found[0] if len(found) == 1 else found

    latest = max(of("Tide Works"), key=lambda o: o.placed)
    pending, hoses = collections.Counter(), collections.Counter()
    for o in c.orders:
        if o.region == "west" and o.status == "pending":
            pending[c.name(o)] += 1
        if o.region == "west" and o.status == "delivered" and o.sku == sku["Suction hose"]:
            hoses[c.name(o)] += o.qty
    placed = collections.Counter(o.region for o in c.orders if fiscal(o.placed) == (2025, 1))
    busiest = max(placed, key=placed.get)
    last = dt.date(2026, 9, 10) + dt.timedelta(c.number("returns", r"Business customers have (\d+) days"))
    supplied = [word for sentence in c.text["suppliers"].split(". ") for word in re.findall(r"(\w+) come from", sentence)]
    details = [name for (name,) in db.execute("select column_name from information_schema.columns where table_schema = 'public'")]
    two_orders = [(640.30, dt.date(2026, 9, 30)), (250.20, dt.date(2026, 10, 1))]
    warranty = lambda s: c.number("warranty", rf"(?i){c.title[s].split()[-1]}s [^.]*?(\d+) month")  # "Harbor pump" is a pump
    parcel, matched = c.everything[1550], c.everything[1638]
    fire_hose, gate_valve = sku["Fire hose"], sku["Gate valve"]
    return {
        "orders for an article never bought": {"orders": sum(o.sku == fire_hose for o in of("Stone Harbour"))},
        "latest order of a customer": {"sku": latest.sku, "pieces": latest.qty},
        "very large orders": {"orders": [o.id for o in c.orders if o.region == "south" and o.placed.year == 2026 and o.total > 20000]},
        "revenue with one article": {"revenue": round(sum(o.total for o in c.orders if o.region == "south" and o.sku == fire_hose and o.status == "delivered" and fiscal(o.placed) == (2025, 2)))},
        "most pending orders": {"customer": only([n for n, count in pending.items() if count == max(pending.values())])},
        "best buyer of an article": {"customer": only([n for n, pieces in hoses.items() if pieces == max(hoses.values())])},
        "busiest region of a quarter": {"region": busiest[0].upper(), "orders": placed[busiest]},
        "closing day in spring": {"day": c.number("holidays", r"on (\d+) May"), "month": 5},
        "lowest salary of a pay band": {"euros": c.number("paybands", r"Band C (\d+) to")},
        "last day for a return": {"day": last.day, "month": last.month},
        "a visitor in the warehouse": {"allowed": "Aisle 4 is closed to visitors" not in c.text["safety"]},
        "supplier nobody wrote down": "there is one" if supplied != ["Pumps", "Hoses"] or any("suppl" in name for name in details) else None,
        "months with many visitors": {"months": sum(v > 400 for v in c.chart.values())},
        "order on a note": {"order": c.note["order"]},
        "cheap articles on promotion": {"skus": [s for s, euros in c.board.items() if euros < 100]},
        "stock of two articles": {"pieces": STOCK["VLV-1"]["on_hand"] + STOCK["VLV-2"]["on_hand"]},
        "two orders on their way": {"both_in_transit": {c.everything[i].status for i in (1012, 1273)} == {"pending"}},
        "tracking number": "there is one" if any("track" in text for text in [*details, *c.text.values()]) else None,
        "revenue of two orders": {"revenue": round(sum(euros for euros, day in two_orders if fiscal(day)[1] == 2))},
        "name of a region": {"code": re.search(r"(\w) for west", " ".join(RULES))[1]},
        "worth of a raise": {"euros": round(c.salary["ben"] * c.raises["ben"] / 100)},
        "order with shipping": {"euros": round(float(parcel.total) + c.number("shipping", r"shipping costs (\d+) euros") * (parcel.total <= c.number("shipping", r"above (\d+) euros")))},
        "euros saved by a discount": {"euros": round(8 * c.price[gate_valve] * c.discount("North Yards") / 100)},
        "selling down to the reorder point": {"euros": round((STOCK[fire_hose]["on_hand"] - STOCK[fire_hose]["reorder_point"]) * c.price[fire_hose])},
        "articles in good supply": {"skus": [s for s, stock in STOCK.items() if stock["on_hand"] > 50]},
        "price match for an order": {"euros": round(matched.qty * (float(matched.unit_price) - c.board[matched.sku]) + c.number("pricematch", r"plus a (\d+) euro"))},
        "pending orders on promotion": {"orders": sum(o.region == "south" and o.status == "pending" and o.sku in c.board for o in c.orders)},
        "longest warranty on promotion": {"sku": max(c.board, key=warranty)},
        "customers without a discount": {"customers": sum(region == "south" and not name.startswith("TEST") and c.discount(name) == 0 for name, region, _ in c.customers.values())},
        "the pending order of one carrier": {"order": only([o.id for o in of("Fen Supply", "pending") if c.carrier(o.id) == "Norpost"])},
    }


if __name__ == "__main__":
    main(FACTS, by_query, by_hand)
