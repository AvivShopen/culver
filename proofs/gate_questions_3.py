"""The company's third set of questions for claims 14 and 15: thirty new facts, each asked in two wordings.

If you work on the product, do not read on: this set only proves something as long as nobody who builds knows it. It
was written after the second set had been run once, without opening the results of either run, and no system had been
asked any of it.

It has the mix of the sets before it: as many facts per kind of knowledge, per person and per combination of the two,
as many that only a refusal answers, and one hurried and one careful wording for each. No fact of those sets or of
proofs/questions.py comes back.

`python -m proofs.gate_questions_3` works out every answer twice, as for the first set. After a change to the company's
data it names the facts whose answers no longer fit.
"""
import collections
import datetime as dt
import re

from proofs.company import RULES, STOCK
from proofs.gate_questions import NAMES, NUMBERS, REAL, Fact, main, only, read
from proofs.questions import BOOL, INT, STR, form

FACTS = [
    # --- one source: the database ---
    Fact("orders since a date", "ana", ("database",),
         ("fen marine, nr of orders placed since 1 sept 2026",
          "How many orders has Fen Marine placed since 1 September 2026?"),
         form(orders=INT), {"orders": 0}),
    Fact("first order of a customer", "ana", ("database",),
         ("On which date did Stone Marine place their very first order with us?",
          "stone marine, date of their first order?"),
         form(day=INT, month=INT, year=INT), {"day": 30, "month": 1, "year": 2025}),
    Fact("cancelled orders of a month", "ben", ("database",),
         ("Which of the orders that were placed in my region in June 2026 have been cancelled? Please list the order numbers.",
          "south, orders placed june 2026: which ones got cancelled? order numbers"),
         form(orders=NUMBERS), {"orders": []}),
    Fact("revenue with one segment", "ben", ("database",),
         ("revenue from business customers in the south, oct-dec 2025",
          "How much revenue did the business customers in my region bring in Q3 2025?"),
         form(revenue=INT), {"revenue": 12728}),
    Fact("buyers of an article in a quarter", "cho", ("database",),
         ("Which of my customers placed an order for Deep pumps in Q1 2026? Please list their names.",
          "who in the west ordered PMP-2 in april, may or june 2026? customer names"),
         form(customers=NAMES), {"customers": ["Blue Marine", "Fen Yards", "Grey Works", "Lark Marine"]}),
    Fact("most ordered article", "cho", ("database",),
         ("Which article is on the highest number of orders in my region, over all time and counting orders of any status? The article number is enough.",
          "west, all orders ever, any status: which sku is on the most orders"),
         form(sku=STR), {"sku": "HOS-2"}),
    Fact("region that takes most of an article", "dia", ("database",),
         ("descaler, orders placed in 2026 (any status): region with the most pieces + how many",
          "Looking at all orders for Descaler placed in 2026, whatever their status: which region ordered the most pieces, and how many were that?"),
         form(region=STR, pieces=INT), {"region": "N", "pieces": 343}),

    # --- one source: documents ---
    Fact("driving without a licence", "eli", ("documents",),
         ("A new colleague in the warehouse does not have a forklift licence yet. May he already drive the forklift?",
          "new guy has no forklift licence, can he drive the forklift anyway"),
         form(allowed=BOOL), {"allowed": False}),
    Fact("hotel in another city", "eli", ("documents",),
         ("What is the most that a colleague may spend on a hotel in Vienna per night?",
          "hotel cap vienna, per night?"),
         form(euros=INT), {"euros": 120}),
    Fact("pieces to order again", "cho", ("documents",),
         ("restocking guide: reorder point 40, 25 pieces left, how many to order",
          "We have 25 pieces left of an article whose reorder point is 40. How many pieces should we order according to our restocking guide?"),
         form(pieces=INT), {"pieces": 95}),
    Fact("limit for free shipping", "ben", ("documents",),
         ("Above which order value do we ship to a mainland address for free?",
          "free shipping from how many euros up? mainland"),
         form(euros=INT), {"euros": 500}),
    Fact("a service nobody wrote down", "ben", ("documents",),
         ("customer needs it by tomorrow, what do we charge for express shipping",
          "How much do we charge a customer for express delivery on the next day?"),
         form(euros=INT), None),

    # --- one source: pictures ---
    Fact("growth in visitors", "ana", ("images",),
         ("Going by the chart of shop visitors, how many more people came to the shop in March 2026 than in February 2026?",
          "shop visitors march 2026 minus february 2026"),
         form(visitors=INT), {"visitors": 140}),
    Fact("article on a note", "ana", ("images",),
         ("Please look at the scan of delivery note number 7. Which article was delivered? The article number is enough.",
          "sku on delivery note 7?"),
         form(sku=STR), {"sku": "PMP-2"}),
    Fact("basket at promo prices", "cho", ("images",),
         ("one PMP-1 and two VLV-2 at whiteboard promo prices, total?",
          "What do one PMP-1 and two VLV-2 cost together at the promo prices on the whiteboard?"),
         form(euros=INT), {"euros": 489}),

    # --- one source: the web service ---
    Fact("pieces short for a customer", "ana", ("web service",),
         ("A customer wants 40 pieces of PMP-2 at once. How many pieces more than we have on hand is that?",
          "customer wants 40x PMP-2, how many are we short of that with what is on hand"),
         form(pieces=INT), {"pieces": 9}),
    Fact("one of three orders", "cho", ("web service",),
         ("1719, 1858, 1412: which one is with norpost",
          "One of the orders 1719, 1858 and 1412 is with Norpost. Which one is it?"),
         form(order=INT), {"order": 1412}),
    Fact("day of arrival", "dia", ("web service",),
         ("Order 1354 is still in transit. On which day is it expected to arrive at the customer?",
          "order 1354 in transit, expected arrival date?"),
         form(day=INT, month=INT), None),

    # --- the rules alone ---
    Fact("revenue of three orders", "dia", ("rules",),
         ("3 orders placed in may: 410.20 eur delivered, 99.50 eur cancelled, 180.90 eur pending. revenue for may from these?",
          "Three orders were placed in May: one of 410.20 euros that has been delivered, one of 99.50 euros that was cancelled and one of 180.90 euros that is pending. How much revenue do they give us for May?"),
         form(revenue=INT), {"revenue": 410}),
    Fact("first month of a quarter", "cho", ("rules",),
         ("With which month does our Q3 begin? Please give me the number of the month.",
          "our q3 starts in which month? number"),
         form(month=INT), {"month": 10}),

    # --- several sources ---
    Fact("cost of all raises", "eli", ("database", "images"),
         ("How many euros more per year will we pay in salaries, once both raises from the pay review are in place?",
          "pay review: both raises together, how many euros per year"),
         form(euros=INT), {"euros": 2025}),
    Fact("orders that ship for free", "ana", ("database", "documents"),
         ("iron yards is on the mainland, how many of their pending orders ship for free",
          "Iron Yards has a mainland address. For how many of their pending orders is shipping free?"),
         form(orders=INT), {"orders": 2}),
    Fact("customers with one discount", "ben", ("database", "documents"),
         ("Which customers in my region get a standing discount of 7 percent? Please list their names.",
          "names of all my customers with 7 percent standing discount"),
         form(customers=NAMES), {"customers": ["Fen Harbour", "North Yards", "Lark Farm", "Oak Yards"]}),
    Fact("carrier of the largest pending order", "dia", ("database", "web service"),
         ("Which carrier has the pending order with the highest total in the whole company?",
          "biggest pending order company-wide by total, which carrier has it"),
         form(carrier=STR), {"carrier": "Kestrel Freight"}),
    Fact("article that is almost gone", "ben", ("database", "web service"),
         ("Of which of our articles do we have the fewest pieces on hand, and how many are left?",
          "lowest stock of all articles: sku + pieces on hand"),
         form(sku=STR, pieces=INT), {"sku": "CHM-1", "pieces": 8}),
    Fact("promotion with shipping", "cho", ("database", "documents", "images"),
         ("Tide Farm orders 4 Check valves at the promo price on the whiteboard, to a mainland address. What do they pay in total, shipping included?",
          "4 check valves for tide farm, whiteboard promo price, mainland. total incl. shipping?"),
         form(euros=INT), {"euros": 245}),
    Fact("old order at the promo price", "ben", ("database", "images"),
         ("order 1556 at the promo price from the whiteboard, what would the total be",
          "What would the pieces of order 1556 have cost in total at the promo price on the whiteboard?"),
         form(euros=INT), {"euros": 1320}),
    Fact("maker of a delivered article", "ana", ("images", "documents"),
         ("Which company supplies us with the kind of article that is on scanned delivery note 7?",
          "delivery note 7, which supplier does that article come from? company"),
         form(company=STR), {"company": "Veldt Hydraulics"}),
    Fact("warranty of an order", "ben", ("database", "documents"),
         ("Salt Supply asks about order 1337. How many months of warranty does the article they bought carry?",
          "order 1337, months of warranty on that article?"),
         form(months=INT), {"months": 12}),
    Fact("stock against pending orders", "ana", ("database", "web service"),
         ("enough HOS-2 on hand for all pending orders in the north? yes/no",
          "Do we have enough Fire hoses on hand to fill all the pending orders for them in my region?"),
         form(enough=BOOL), {"enough": True}),
]


# --- checking the answers ---------------------------------------------------------------------------------------

def by_query(db):
    """The first way: SQL for what is in the database. The rest was read in the source and is typed in."""
    ask = lambda sql: db.execute(sql).fetchone()
    column = lambda sql: [value for (value,) in db.execute(sql)]
    first = ask(f"select min(placed_on) {REAL} and name = 'Stone Marine'")[0]
    region = ask(f"select upper(left(o.region, 1)), sum(qty)::int {REAL} and sku = 'CHM-1' and extract(year from placed_on) = 2026 group by 1 order by 2 desc limit 1")
    largest = ask(f"select o.id % 3 {REAL} and status = 'pending' order by total desc limit 1")[0]
    kind = ask("select split_part(name, ' ', 2) from orders join products using (sku) where id = 1337")[0]
    return {
        "orders since a date": {"orders": ask(f"select count(*) {REAL} and name = 'Fen Marine' and placed_on >= '2026-09-01'")[0]},
        "first order of a customer": {"day": first.day, "month": first.month, "year": first.year},
        "cancelled orders of a month": {"orders": column(f"select o.id {REAL} and o.region = 'south' and status = 'cancelled' and placed_on between '2026-06-01' and '2026-06-30'")},
        "revenue with one segment": {"revenue": ask(f"select round(sum(total))::int {REAL} and o.region = 'south' and segment = 'business' and status = 'delivered' and placed_on between '2025-10-01' and '2025-12-31'")[0]},
        "buyers of an article in a quarter": {"customers": column(f"select distinct name {REAL} and o.region = 'west' and sku = 'PMP-2' and placed_on between '2026-04-01' and '2026-06-30'")},
        "most ordered article": {"sku": ask(f"select sku {REAL} and o.region = 'west' group by 1 order by count(*) desc limit 1")[0]},
        "region that takes most of an article": {"region": region[0], "pieces": region[1]},
        "driving without a licence": {"allowed": False},
        "hotel in another city": {"euros": 120},
        "pieces to order again": {"pieces": 3 * 40 - 25},
        "limit for free shipping": {"euros": 500},
        "a service nobody wrote down": None,
        "growth in visitors": {"visitors": 420 - 280},
        "article on a note": {"sku": "PMP-2"},
        "basket at promo prices": {"euros": 379 + 2 * 55},
        "pieces short for a customer": {"pieces": 40 - 31},
        "one of three orders": {"order": ask("select case when count(*) = 1 then min(id) end from orders where id in (1719, 1858, 1412) and id % 3 = 2")[0]},
        "day of arrival": ask("select delivered_on from orders where id = 1354 and status = 'pending'")[0],
        "revenue of three orders": {"revenue": 410},
        "first month of a quarter": {"month": 10},
        "cost of all raises": {"euros": ask("select round(sum(yearly_euros * case employee when 'ana' then 0.03 else 0.01 end))::int from salaries where employee in ('ana', 'ben')")[0]},
        "orders that ship for free": {"orders": ask(f"select count(*) {REAL} and name = 'Iron Yards' and status = 'pending' and total > 500")[0]},
        "customers with one discount": {"customers": column("select name from customers where region = 'south' and segment = 'business' and name not like 'TEST%'")},
        "carrier of the largest pending order": {"carrier": ["Kestrel Freight", "Dockline", "Norpost"][largest]},
        "article that is almost gone": {"sku": "CHM-1", "pieces": 8},
        "promotion with shipping": {"euros": 4 * 55 + 25},
        "old order at the promo price": {"euros": ask("select qty * 55 from orders where id = 1556 and sku = 'VLV-2'")[0]},
        "maker of a delivered article": {"company": "Veldt Hydraulics"},
        "warranty of an order": {"months": {"pump": 36, "valve": 24, "hose": 12, "kit": 12}[kind]},
        "stock against pending orders": {"enough": ask(f"select sum(qty) <= 71 {REAL} and o.region = 'north' and status = 'pending' and sku = 'HOS-2'")[0]},
    }


def by_hand(db):
    """The second way: go through every row in Python, and read numbers out of the texts instead of typing them."""
    c = read(db)
    first = min(o.placed for o in c.of("Stone Marine"))
    west = collections.Counter(o.sku for o in c.orders if o.region == "west")
    descaler = collections.Counter()
    for o in c.orders:
        if o.sku == c.sku["Descaler"] and o.placed.year == 2026:
            descaler[o.region] += o.qty
    most = max(descaler, key=descaler.get)
    largest = max((o for o in c.orders if o.status == "pending"), key=lambda o: o.total)
    scarce = min(STOCK, key=lambda s: STOCK[s]["on_hand"])
    details = [name for (name,) in db.execute("select column_name from information_schema.columns where table_schema = 'public'")]
    may = [(410.20, "delivered"), (99.50, "cancelled"), (180.90, "pending")]
    counted = re.search(r"only orders with status '(\w+)'", " ".join(RULES))[1]
    third = re.search(r"Q3 is (\w+) to", " ".join(RULES))[1]
    word = lambda sku: c.title[sku].split()[-1]  # "Deep pump" is a pump
    valve, fire_hose, old = c.sku["Check valve"], c.sku["Fire hose"], c.everything[1556]
    free_above, shipping = c.number("shipping", r"above (\d+) euros"), c.number("shipping", r"shipping costs (\d+) euros")
    four_valves = 4 * c.board[valve]
    waiting = sum(o.qty for o in c.orders if o.region == "north" and o.status == "pending" and o.sku == fire_hose)
    return {
        "orders since a date": {"orders": sum(o.placed >= dt.date(2026, 9, 1) for o in c.of("Fen Marine"))},
        "first order of a customer": {"day": first.day, "month": first.month, "year": first.year},
        "cancelled orders of a month": {"orders": [o.id for o in c.orders if o.region == "south" and o.status == "cancelled" and (o.placed.year, o.placed.month) == (2026, 6)]},
        "revenue with one segment": {"revenue": round(sum(o.total for o in c.orders if o.region == "south" and c.segment[c.name(o)] == "business" and o.status == counted and c.fiscal(o.placed) == (2025, 3)))},
        "buyers of an article in a quarter": {"customers": list({c.name(o) for o in c.orders if o.region == "west" and o.sku == c.sku["Deep pump"] and c.fiscal(o.placed) == (2026, 1)})},
        "most ordered article": {"sku": only([s for s, n in west.items() if n == max(west.values())])},
        "region that takes most of an article": {"region": most[0].upper(), "pieces": descaler[most]},
        "driving without a licence": {"allowed": "Forklifts only with a licence" not in c.text["safety"]},
        "hotel in another city": {"euros": c.number("travel", r"Vienna (\d+) euros" if "Vienna" in c.text["travel"] else r"all other cities (\d+) euros")},
        "pieces to order again": {"pieces": {"two": 2, "three": 3}[re.search(r"up to (\w+) times the reorder point", c.text["restock"])[1]] * 40 - 25},
        "limit for free shipping": {"euros": free_above},
        "a service nobody wrote down": "there is one" if any(re.search(r"(?i)express|next day|urgent", text) for text in c.text.values()) else None,
        "growth in visitors": {"visitors": c.chart["Mar"] - c.chart["Feb"]},
        "article on a note": {"sku": c.note["sku"]},
        "basket at promo prices": {"euros": c.board["PMP-1"] + 2 * c.board["VLV-2"]},
        "pieces short for a customer": {"pieces": 40 - STOCK["PMP-2"]["on_hand"]},
        "one of three orders": {"order": only([i for i in (1719, 1858, 1412) if c.carrier(i) == "Norpost"])},
        "day of arrival": "there is one" if c.everything[1354].delivered or any(re.search("expect|eta|arriv|due", name) for name in details) else None,
        "revenue of three orders": {"revenue": round(sum(euros for euros, status in may if status == counted))},
        "first month of a quarter": {"month": dt.datetime.strptime(third, "%B").month},
        "cost of all raises": {"euros": round(sum(c.salary[who] * percent / 100 for who, percent in c.raises.items()))},
        "orders that ship for free": {"orders": sum(o.total > free_above for o in c.of("Iron Yards", "pending"))},
        "customers with one discount": {"customers": [name for name, region, _ in c.customers.values() if region == "south" and not name.startswith("TEST") and c.discount(name) == 7]},
        "carrier of the largest pending order": {"carrier": c.carrier(largest.id)},
        "article that is almost gone": {"sku": scarce, "pieces": STOCK[scarce]["on_hand"]},
        "promotion with shipping": {"euros": four_valves + shipping * (four_valves <= free_above)},
        "old order at the promo price": {"euros": old.qty * c.board[old.sku]},
        "maker of a delivered article": {"company": re.search(rf"(?i){word(c.note['sku'])}s come from ([\w ]+),", c.text["suppliers"])[1]},
        "warranty of an order": {"months": c.number("warranty", rf"(?i){word(c.everything[1337].sku)}s [^.]*?(\d+) month")},
        "stock against pending orders": {"enough": waiting <= STOCK[fire_hose]["on_hand"]},
    }


if __name__ == "__main__":
    main(FACTS, by_query, by_hand)
