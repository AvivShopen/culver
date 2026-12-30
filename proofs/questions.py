"""Questions with reference answers. The answers come from plain SQL and the source data, never from a model."""
import datetime as dt

from proofs.company import CARRIERS, STOCK, note_order, one

INT, STR, BOOL = {"type": "integer"}, {"type": "string"}, {"type": "boolean"}
CODE = {"N": "north", "S": "south", "W": "west"}
REAL = "customer_id in (select id from customers where name not like 'TEST%%')"  # rule 4
DAYS = {"standard": 14, "business": 30, "key": 60}
PCT = {"standard": 0, "business": 7, "key": 12}


def form(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def r0(x):
    return int(float(x or 0) + .5)


def revenue(db, where, *a):
    return r0(one(db, f"select sum(total) from orders where status = 'delivered' and {REAL} and {where}", *a)[0])


def cust(db, region, segment, n=0):
    return db.execute("""select c.id, c.name, c.segment from customers c where region = %s and segment = %s and name not like 'TEST%%'
        and (select count(*) from orders o where o.customer_id = c.id and status = 'delivered') > 3 order by c.id offset %s limit 1""", [region, segment, n]).fetchone()


def twenty(db):
    """(id, kinds of knowledge needed, caller, question, form, right answer)"""
    n = note_order(db)
    out = [
        ("db1", 1, "ana", "What was my region's revenue in fiscal Q1 of 2026 (April to June 2026)?", form(revenue=INT), {"revenue": revenue(db, "region = 'north' and placed_on between '2026-04-01' and '2026-06-30'")}),
        ("db2", 1, "ben", "How many orders are currently pending in my region?", form(pending=INT), {"pending": one(db, f"select count(*) from orders where region = 'south' and status = 'pending' and {REAL}")[0]}),
        ("db3", 1, "dia", "Which region had the highest revenue in May 2026, and how much was it?", form(region=STR, revenue=INT),
         (lambda r: {"region": r[0][0].upper(), "revenue": r0(r[1])})(one(db, f"select region, sum(total) from orders where status = 'delivered' and {REAL} and placed_on between '2026-05-01' and '2026-05-31' group by 1 order by 2 desc limit 1"))),
        ("db4", 1, "dia", "Who was our biggest customer by revenue in 2025?", form(customer=STR),
         {"customer": one(db, "select c.name from orders o join customers c on c.id = customer_id where status = 'delivered' and name not like 'TEST%%' and placed_on between '2025-01-01' and '2025-12-31' group by 1 order by sum(total) desc limit 1")[0]}),
        ("doc1", 1, "cho", "What is the hotel cap per night for Paris?", form(euros=INT), {"euros": 190}),
        ("doc2", 1, "ana", "How many months of warranty does a valve have?", form(months=INT), {"months": 24}),
        ("doc3", 1, "eli", "What is the top of pay band B?", form(euros=INT), {"euros": 68000}),
        ("api1", 1, "ben", "How many pieces of HOS-2 do we have on hand?", form(pieces=INT), {"pieces": STOCK["HOS-2"]["on_hand"]}),
        ("api2", 1, "ana", f"Which carrier handles order {n['id']}?", form(carrier=STR), {"carrier": CARRIERS[n["id"] % 3]}),
        ("img1", 1, "ana", "According to scanned delivery note 7, how many pieces were received?", form(pieces=INT), {"pieces": n["qty"] - 2}),
        ("img2", 1, "ben", "What promo price does the whiteboard show for VLV-2?", form(euros=INT), {"euros": 55}),
        ("img3", 1, "cho", "In which month of 2026 did the shop have the most visitors, and how many?", form(month=STR, visitors=INT), {"month": "May", "visitors": 640}),
    ]
    c = cust(db, "north", "business")
    out.append(("mix1", 2, "ana", f"What standing discount, in percent, does {c[1]} get?", form(percent=INT), {"percent": PCT[c[2]]}))
    c = cust(db, "south", "key")
    o = one(db, "select id from orders where customer_id = %s order by placed_on desc, id desc limit 1", c[0])[0]
    st = {"delivered": "delivered", "pending": "in transit", "cancelled": "stopped"}[one(db, "select status from orders where id = %s", o)[0]]
    out.append(("mix2", 2, "ben", f"Take the most recently placed order of {c[1]}. What are its order number, carrier and shipping status according to the shipping service?",
                form(order=INT, carrier=STR, status=STR), {"order": o, "carrier": CARRIERS[o % 3], "status": st}))
    for i, (k, region, who, seg, late) in enumerate([("mix3", "west", "cho", "business", 21), ("mix4", "north", "ana", "standard", 17)]):
        c = cust(db, region, seg)
        o, d = one(db, "select id, delivered_on from orders where customer_id = %s and status = 'delivered' and sku <> 'CHM-1' order by id limit 1", c[0])
        day = d + dt.timedelta(late)
        out.append((k, 2, who, f"{c[1]} wants to return order {o} on {day}. Is that still allowed, and what is the last allowed day?",
                    form(allowed=BOOL, last_day=STR), {"allowed": late <= DAYS[seg], "last_day": str(d + dt.timedelta(DAYS[seg]))}))
    out.append(("mix5", 2, "ana", "Compare scanned delivery note 7 with the order it belongs to in the database. How many pieces were ordered, received and missing?",
                form(ordered=INT, received=INT, missing=INT), {"ordered": n["qty"], "received": n["qty"] - 2, "missing": 2}))
    out.append(("mix6", 2, "dia", "How many pieces of PMP-1 are on pending orders in total, how many are on hand, and how many are we short?", form(pending=INT, on_hand=INT, short=INT),
                (lambda q: {"pending": q, "on_hand": 14, "short": max(0, q - 14)})(int(one(db, f"select coalesce(sum(qty), 0) from orders where sku = 'PMP-1' and status = 'pending' and {REAL}")[0]))))
    out.append(("mix7", 2, "ben", "Following our restocking guide, how many pieces of HOS-1 should we order now?", form(pieces=INT), {"pieces": 3 * 50 - 12}))
    out.append(("mix8", 2, "cho", "A customer bought 4 pieces of PMP-1 in one order at 420 euros each. Using the promo price on the whiteboard and our price match promise, how much do we refund in total?",
                form(euros=INT), {"euros": 4 * (420 - 379) + 5}))
    return out


def easy(db):
    """Ten simple text-only questions for comparing models."""
    n = note_order(db)
    c = cust(db, "north", "key")
    return [
        ("e1", "ana", "How many months of warranty does a pump have?", form(months=INT), {"months": 36}),
        ("e2", "ana", "What is the hotel cap per night for Berlin?", form(euros=INT), {"euros": 140}),
        ("e3", "ana", "Who is our contact at the pump supplier?", form(name=STR), {"name": "Mira Osei"}),
        ("e4", "ana", "Within how many minutes must a spill be reported?", form(minutes=INT), {"minutes": 10}),
        ("e5", "ana", "How many pieces of SEA-1 are on hand?", form(pieces=INT), {"pieces": 640}),
        ("e6", "ana", "What is the reorder point of VLV-1?", form(pieces=INT), {"pieces": 80}),
        ("e7", "ana", f"Which carrier handles order {n['id']}?", form(carrier=STR), {"carrier": CARRIERS[n["id"] % 3]}),
        ("e8", "ana", "How many orders are pending in my region?", form(pending=INT), {"pending": one(db, f"select count(*) from orders where region = 'north' and status = 'pending' and {REAL}")[0]}),
        ("e9", "ana", f"Which segment is the customer {c[1]} in?", form(segment=STR), {"segment": "key"}),
        ("e10", "ana", f"Which article (sku) was sold in order {n['id']}?", form(sku=STR), {"sku": n["sku"]}),
    ]


def thirty(db):
    """Requests whose right answer changes because of a rule. The rule itself is never mentioned."""
    out = []
    months = [(2025, 3), (2025, 6), (2025, 9), (2025, 11), (2026, 2), (2026, 5), (2026, 7), (2026, 10)]
    for i, (y, m) in enumerate(months):  # rules 1 and 2
        who, region = (("ana", "north"), ("ben", "south"))[i % 2]
        a, b = dt.date(y, m, 1), dt.date(y + m // 12, m % 12 + 1, 1)
        out.append((f"revenue-{y}-{m}", who, f"What was the revenue in my region in {a:%B %Y}?", form(revenue=INT), {"revenue": revenue(db, "region = %s and placed_on >= %s and placed_on < %s", region, a, b)}))
    for i, (q, y) in enumerate([(1, 2025), (2, 2025), (3, 2025), (4, 2026), (1, 2026), (2, 2026), (3, 2026)]):  # rule 3
        a = dt.date(y, {1: 4, 2: 7, 3: 10, 4: 1}[q], 1)
        b = dt.date(y + (a.month + 3 > 12), (a.month + 2) % 12 + 1, 1)
        who, region = (("ana", "north"), ("ben", "south"))[i % 2]
        out.append((f"quarter-{q}-{y}", who, f"How many orders were placed in my region in Q{q}, in the part of that quarter that falls in calendar year {y}? Count orders of every status.",
                    form(orders=INT), {"orders": one(db, f"select count(*) from orders where {REAL} and region = %s and placed_on >= %s and placed_on < %s", region, a, b)[0]}))
    for i, sku in enumerate(["PMP-1", "PMP-2", "VLV-1", "VLV-2", "HOS-1", "HOS-2", "SEA-1"]):  # rule 4
        out.append((f"test-accounts-{sku}", "cho", f"How many orders for {sku}, of any status, does my region have in total?", form(orders=INT),
                    {"orders": one(db, f"select count(*) from orders where {REAL} and region = 'west' and sku = %s", sku)[0]}))
    for sku in ["PMP-1", "PMP-2", "VLV-1", "VLV-2", "HOS-1", "HOS-2", "SEA-1", "CHM-1"]:  # rules 5, 1, 4
        out.append((f"code-{sku}", "dia", f"Which region has the highest revenue with {sku} over all time?", form(region=STR),
                    {"region": one(db, f"select region from orders where status = 'delivered' and {REAL} and sku = %s group by 1 order by sum(total) desc limit 1", sku)[0][0].upper()}))
    return out


def right(got, want):
    if not isinstance(got, dict) or set(got) != set(want):
        return False
    norm = lambda v: v.strip().lower() if isinstance(v, str) else v
    return all(norm(got[k]) == norm(v) or (k == "month" and str(got[k]).lower().startswith("may")) for k, v in want.items())
