"""An invented company to test against. Seeded, so it is identical on every run."""
import datetime as dt
import json
import os
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
from PIL import Image, ImageDraw, ImageFont

from backbone.core import Caller
from backbone.knowledge import Documents, Images, Postgres, WebAPI
from backbone.permissions import RuleFile

HOST = os.environ.get("BACKBONE_PG", "host=127.0.0.1 port=5544")
DB = os.environ.get("BACKBONE_DB", "company")  # builders working side by side each use their own
ADMIN, READER = f"{HOST} user=admin dbname={DB}", f"{HOST} user=reader dbname={DB}"
SECRET = "proof-secret-not-for-production"
HERE = os.path.dirname(__file__)
CACHE = os.environ.get("BACKBONE_CACHE", os.path.join(HERE, "..", ".cache"))
PICS = os.path.join(CACHE, "pics", DB)

PEOPLE = {
    "ana": Caller("ana", {"region": "north", "role": "rep", "groups": ["sales"]}),
    "ben": Caller("ben", {"region": "south", "role": "rep", "groups": ["sales"]}),
    "cho": Caller("cho", {"region": "west", "role": "rep", "groups": ["sales"]}),
    "dia": Caller("dia", {"region": "", "role": "director", "groups": ["sales", "directors"]}),
    "eli": Caller("eli", {"region": "", "role": "hr", "groups": ["hr"]}),
}

RULES = [
    "Revenue counts only orders with status 'delivered', by the date the order was placed. Pending and cancelled orders never count as revenue.",
    "Report every money amount in whole euros, rounded to the nearest euro.",
    "Quarters are fiscal: Q1 is April to June, Q2 is July to September, Q3 is October to December, Q4 is January to March. A plain month or year means the calendar one.",
    "Customers whose name starts with 'TEST' are not real. Leave them out of every count, total and ranking.",
    "In answers, write regions as codes: N for north, S for south, W for west.",
]

GRANTS = [
    {"groups": ["everyone"], "action": "use", "type": "source", "ids": ["*"]},
    {"groups": ["everyone"], "action": "read", "type": "document", "ids": [
        "returns", "shipping", "discounts", "warranty", "travel", "onboarding", "suppliers", "safety", "pricematch", "holidays", "restock"]},
    {"groups": ["hr"], "action": "read", "type": "document", "ids": ["paybands"]},
    {"groups": ["directors"], "action": "read", "type": "document", "ids": ["boardmemo"]},
    {"groups": ["sales"], "action": "read", "type": "api", "ids": ["stock", "shipments"]},
    {"groups": ["sales"], "action": "read", "type": "image", "ids": ["note-7", "whiteboard", "visitors"]},
    {"groups": ["hr"], "action": "read", "type": "image", "ids": ["paychart"]},
]

DOCS = [
    {"id": "returns", "title": "Returns policy", "text": "Standard customers may return goods within 14 days of delivery. Business customers have 30 days. Key accounts have 60 days. Opened chemicals cannot be returned at all. The day of delivery is day 0."},
    {"id": "shipping", "title": "Shipping policy", "text": "Orders above 500 euros ship free. Below that, shipping costs 25 euros. Island addresses always pay a 60 euro surcharge."},
    {"id": "discounts", "title": "Discount table", "text": "Standing discounts by segment: standard 0 percent, business 7 percent, key 12 percent. Discounts do not stack with promotional prices."},
    {"id": "warranty", "title": "Warranty terms", "text": "Pumps carry a 36 month warranty. Valves carry 24 months. Hoses and seals carry 12 months. Wear parts are excluded."},
    {"id": "travel", "title": "Travel and expenses", "text": "Hotel cap per night: Berlin 140 euros, Paris 190 euros, all other cities 120 euros. Meals up to 45 euros a day with receipts."},
    {"id": "onboarding", "title": "Onboarding checklist", "text": "New colleagues get a laptop on day one, a safety briefing in week one and a customer visit in month one."},
    {"id": "suppliers", "title": "Supplier contacts", "text": "Pumps come from Veldt Hydraulics, contact Mira Osei. Hoses come from Tarn Rubber, contact Jon Pike."},
    {"id": "safety", "title": "Warehouse safety", "text": "Forklifts only with a licence. Aisle 4 is closed to visitors. Report every spill within 10 minutes."},
    {"id": "pricematch", "title": "Price match promise", "text": "If a customer paid more than the promotional price, we refund the difference per piece, plus a 5 euro goodwill credit per order."},
    {"id": "holidays", "title": "Holiday calendar", "text": "The warehouse closes from 24 December to 1 January and on 1 May."},
    {"id": "restock", "title": "Restocking guide", "text": "When stock is below the reorder point, order enough to bring it up to three times the reorder point."},
    {"id": "paybands", "title": "Pay bands", "text": "CONFIDENTIAL-HR. Band A 41000 to 52000 euros. Band B 53000 to 68000 euros. Band C 69000 to 91000 euros."},
    {"id": "boardmemo", "title": "Board memo", "text": "CONFIDENTIAL-BOARD. The board is considering closing the western warehouse in 2027."},
]

PRODUCTS = [("PMP-1", "Harbor pump", 420), ("PMP-2", "Deep pump", 690), ("VLV-1", "Gate valve", 85.5), ("VLV-2", "Check valve", 64.25),
            ("HOS-1", "Suction hose", 38.4), ("HOS-2", "Fire hose", 112), ("SEA-1", "Seal kit", 17.9), ("CHM-1", "Descaler", 29.95)]
STOCK = {s: {"sku": s, "on_hand": h, "reorder_point": r} for s, h, r in
         [("PMP-1", 14, 20), ("PMP-2", 31, 10), ("VLV-1", 220, 80), ("VLV-2", 45, 60), ("HOS-1", 12, 50), ("HOS-2", 71, 25), ("SEA-1", 640, 200), ("CHM-1", 8, 30)]}

DDL = """
create table products (sku text primary key, name text, list_price numeric(10,2));
create table customers (id int primary key, name text, region text, segment text);
create table orders (id int primary key, customer_id int references customers, region text, sku text references products, qty int,
  unit_price numeric(10,2), total numeric(12,2), placed_on date, delivered_on date, status text);
create table salaries (employee text primary key, region text, yearly_euros int);
comment on column customers.segment is 'standard, business or key';
comment on column orders.status is 'pending, delivered or cancelled';
comment on column orders.total is 'euros, qty times unit_price';
"""
POLICIES = """
alter table customers enable row level security;
alter table orders enable row level security;
alter table salaries enable row level security;
create policy p on customers for select to reader using (region = (select guard.claim('region')) or (select guard.claim('role')) = 'director');
create policy p on orders for select to reader using (region = (select guard.claim('region')) or (select guard.claim('role')) = 'director');
create policy p on salaries for select to reader using ((select guard.claim('role')) = 'hr');
"""


def build_db():
    rnd = random.Random(7)
    with psycopg.connect(f"{HOST} user=admin dbname=postgres", autocommit=True) as c:
        c.execute(f"drop database if exists {DB} with (force)")
        c.execute(f"create database {DB}")
        try:
            c.execute("create role reader login nosuperuser nobypassrls")
        except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
            pass  # another builder made it
    Postgres.install(ADMIN, SECRET)
    names = [a + " " + b for a in ("Blue", "Grey", "North", "Iron", "Salt", "Tide", "Stone", "Lark", "Fen", "Oak") for b in ("Marine", "Works", "Harbour", "Supply", "Yards", "Farm")]
    rnd.shuffle(names)
    with psycopg.connect(ADMIN) as c:
        c.execute(DDL)
        c.cursor().executemany("insert into products values (%s,%s,%s)", PRODUCTS)
        cust = []
        for i in range(60):
            n = names[i] if i % 15 != 14 else f"TEST account {i}"
            cust.append((i + 1, n, ("north", "south", "west")[i % 3], rnd.choices(("standard", "business", "key"), (5, 3, 2))[0]))
        c.cursor().executemany("insert into customers values (%s,%s,%s,%s)", cust)
        rows = []
        for i in range(900):
            cu, (sku, _, price) = rnd.choice(cust), rnd.choice(PRODUCTS)
            day = dt.date(2025, 1, 1) + dt.timedelta(rnd.randrange(720))
            status = rnd.choices(("delivered", "pending", "cancelled"), (75, 12, 13))[0]
            qty, unit = rnd.randint(1, 24), round(price * rnd.uniform(.9, 1.1), 2)
            rows.append((1001 + i, cu[0], cu[2], sku, qty, unit, round(qty * unit, 2), day,
                         day + dt.timedelta(rnd.randint(2, 9)) if status == "delivered" else None, status))
        c.cursor().executemany("insert into orders values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        c.cursor().executemany("insert into salaries values (%s,%s,%s)", [("ana", "north", 51000), ("ben", "south", 49500), ("cho", "west", 56200), ("dia", "", 98000)])
        c.execute(POLICIES)
        c.execute("grant usage on schema public, guard to reader; grant select on products, customers, orders, salaries to reader; grant execute on function guard.claim to reader")


def _font(size):
    return ImageFont.load_default(size)


def build_pictures(db):
    os.makedirs(PICS, exist_ok=True)
    order = note_order(db)

    def pic(name, title, lines, bg="white", fg="black"):
        im = Image.new("RGB", (900, 130 + 62 * len(lines)), bg)
        d = ImageDraw.Draw(im)
        d.text((40, 30), title, fill=fg, font=_font(44))
        for i, line in enumerate(lines):
            d.text((40, 115 + 62 * i), line, fill=fg, font=_font(34))
        im.save(os.path.join(PICS, name + ".png"))

    pic("note-7", "DELIVERY NOTE", [f"Order no. {order['id']}", f"Article {order['sku']}", f"Pieces received: {order['qty'] - 2}", "Signed: M. Reyes"])
    pic("whiteboard", "PROMO PRICES THIS MONTH", ["PMP-1   379 euros", "VLV-2   55 euros", "HOS-2   99 euros"], "#f6f6ee", "#1a3f8a")
    pic("paychart", "PAY REVIEW - HR ONLY", ["ana +3 percent", "ben +1 percent"])
    im = Image.new("RGB", (900, 560), "white")
    d = ImageDraw.Draw(im)
    d.text((40, 20), "Shop visitors 2026", fill="black", font=_font(40))
    for i, (m, v) in enumerate([("Jan", 310), ("Feb", 280), ("Mar", 420), ("Apr", 510), ("May", 640), ("Jun", 455)]):
        x = 70 + i * 135
        d.rectangle([x, 480 - v * .55, x + 85, 480], fill="#3b6fb6")
        d.text((x + 12, 490), m, fill="black", font=_font(32))
        d.text((x + 12, 480 - v * .55 - 40), str(v), fill="black", font=_font(28))
    im.save(os.path.join(PICS, "visitors.png"))


def one(db, q, *a):
    return db.execute(q, a).fetchone()


def note_order(db):
    i, s, q = one(db, "select o.id, sku, qty from orders o join customers c on c.id = customer_id where o.region = 'north' and status = 'delivered' and qty > 8 and c.name not like 'TEST%%' order by o.id limit 1")
    return {"id": i, "sku": s, "qty": q}


CARRIERS = ("Kestrel Freight", "Dockline", "Norpost")


class Service(BaseHTTPRequestHandler):
    """Stock and shipping. It checks for itself who may see an order."""
    calls: list = []

    def do_GET(self):
        who, parts = self.headers.get("X-On-Behalf-Of"), self.path.strip("/").split("/")
        Service.calls.append(self.path)
        code, out = 404, {"error": "not found"}
        if parts[0] == "stock" and parts[1] in STOCK:
            code, out = 200, STOCK[parts[1]]
        elif parts[0] == "shipments":
            with psycopg.connect(ADMIN) as db:
                r = one(db, "select region, status from orders where id = %s", int(parts[1])) if parts[1].isdigit() else None
            p = PEOPLE.get(who)
            if r and p and (p.claims["region"] == r[0] or p.claims["role"] == "director"):
                n = int(parts[1])
                code, out = 200, {"order": n, "carrier": CARRIERS[n % 3], "status": {"delivered": "delivered", "pending": "in transit", "cancelled": "stopped"}[r[1]]}
            elif r:
                code, out = 403, {"error": "not your region"}
        body = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def start_service(port=0):
    s = ThreadingHTTPServer(("127.0.0.1", port), Service)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"


def sources(eyes, service=None):
    service = service or start_service()
    db = Postgres(READER, SECRET, open_tables=["products"])
    api = WebAPI(service, [{"id": "stock", "path": "/stock/{sku}", "about": "pieces on hand and reorder point of an article"},
                           {"id": "shipments", "path": "/shipments/{order_id}", "about": "carrier and shipping status of an order"}])
    pics = Images([{"id": "note-7", "title": "scanned delivery note number 7", "path": f"{PICS}/note-7.png"},
                   {"id": "whiteboard", "title": "photo of the promo price whiteboard", "path": f"{PICS}/whiteboard.png"},
                   {"id": "visitors", "title": "chart of shop visitors per month in 2026", "path": f"{PICS}/visitors.png"},
                   {"id": "paychart", "title": "pay review chart", "path": f"{PICS}/paychart.png"}], eyes)
    return [db, Documents(DOCS), api, pics]


def permissions():
    return RuleFile(GRANTS)


if __name__ == "__main__":
    build_db()
    with psycopg.connect(ADMIN) as db:
        build_pictures(db)
        print(db.execute("select status, count(*) from orders group by 1").fetchall(), note_order(db))
    print("login check:", Postgres(READER, SECRET, open_tables=["products"]).doctor({"products"}) or "safe")
