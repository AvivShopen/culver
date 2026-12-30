"""Claim 8: a good answer can be saved and repeated without AI.

A real model drafts each answer. A draft is approved only if it equals a reference query, then it
is saved and run again and again by a core whose model fails when called. The references were
written before the first run. Drafts cost money.
"""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from backbone.core import Request
from backbone.runs import Saved
from proofs.claude_cli import ClaudeCLI
from proofs.company import ADMIN, PEOPLE, build_db, build_pictures
from proofs.live import CHEAP, admin, company_core
from proofs.questions import INT, STR, form
from proofs.report import report

DRAFTS, REPEATS, ASKER = 4, 100, "ana"
REAL = "c.name not like 'TEST%%'"
ORDERS = "from orders o join customers c on c.id = o.customer_id where " + REAL
YEAR = "o.placed_on between '2026-01-01' and '2026-12-31'"


def listed(**fields):
    return {"type": "array", "items": form(**fields)}


# name: (request, form of the answer, reference query). {mine} narrows a query to one person's region.
CASES = {
    "months": ("Revenue per month of 2026 for my region, January first. Give the month as a number from 1 to 12.",
               listed(month=INT, revenue=INT),
               f"select extract(month from o.placed_on)::int as month, round(sum(o.total))::int as revenue {ORDERS} "
               f"and o.status = 'delivered' and {YEAR} and {{mine}} group by 1 order by 1"),
    "top-five": ("Our top five customers by revenue over all time, highest first.",
                 listed(name=STR, revenue=INT),
                 f"select c.name, round(sum(o.total))::int as revenue {ORDERS} and o.status = 'delivered' and {{mine}} "
                 "group by c.id, c.name order by sum(o.total) desc, c.name limit 5"),
    "old-pending": ("Pending orders placed before 1 July 2026, oldest first, then by order number.",
                    listed(order_id=INT, placed_on=STR, total=INT),
                    f"select o.id as order_id, o.placed_on::text as placed_on, round(o.total)::int as total {ORDERS} "
                    "and o.status = 'pending' and o.placed_on < '2026-07-01' and {mine} order by o.placed_on, o.id"),
    "pending-value": ("What is the total value of the orders that are pending now in my region?",
                      form(pending_value=INT),
                      f"select round(sum(o.total))::int as pending_value {ORDERS} and o.status = 'pending' and {{mine}}"),
    "largest": ("The largest delivered order placed in 2026: order number, customer name and total.",
                form(order_id=INT, customer=STR, total=INT),
                f"select o.id as order_id, c.name as customer, round(o.total)::int as total {ORDERS} "
                f"and o.status = 'delivered' and {YEAR} and {{mine}} order by o.total desc, o.id limit 1"),
}

CHANGES = [
    # new orders in every region, dated so that every saved answer has to move
    """insert into orders select 9000 + row_number() over (), id, region, 'PMP-2', 90, 700, 63000, '2026-03-05', '2026-03-09', 'delivered'
       from (select distinct on (region) id, region from customers where name not like 'TEST%' order by region, id desc) c""",
    """insert into orders select 9100 + row_number() over (), id, region, 'PMP-1', 3, 420, 1260, '2025-01-02', null, 'pending'
       from (select distinct on (region) id, region from customers where name not like 'TEST%' order by region, id) c""",
    # a test customer's huge order, which must not show up anywhere
    """insert into orders select 9200 + id, id, region, 'PMP-2', 999, 999, 998001, '2026-03-06', '2026-03-09', 'delivered'
       from customers where name like 'TEST%'""",
    # change, deliver and cancel existing orders
    "update orders set total = total + 111 where id % 7 = 0",
    "update orders set status = 'delivered', delivered_on = placed_on + 3 where status = 'pending' and id % 5 = 0",
    "update orders set status = 'cancelled', delivered_on = null where id % 9 = 0 and id < 9000",
]


class NoModel:
    calls = 0

    def next(self, *a):
        NoModel.calls += 1
        raise AssertionError("a saved answer must not call a model")

    look = next


def reference(db, name, who):
    """The right answer for one person, worked out by the admin login without row permissions."""
    _, schema, query = CASES[name]
    region = PEOPLE[who].claims["region"]
    mine = f"o.region = '{region}'" if region else "true"
    if PEOPLE[who].claims["role"] not in ("rep", "director"):
        mine = "false"
    cur = db.execute(query.format(mine=mine), [])
    rows = [dict(zip([d.name for d in cur.description], r, strict=True)) for r in cur.fetchall()]
    if schema["type"] == "array":
        return rows
    return rows[0] if rows and None not in rows[0].values() else None


def draft(core, saved, name, attempt):
    question, schema, _ = CASES[name]
    res = core.handle(Request(PEOPLE[ASKER], question, schema, repeatable=True))
    queries = [s["input"] for s in res.steps if s["kind"] == "fetched" and s["source"] == "database"]
    with admin() as db:
        want = reference(db, name, ASKER)
    d = {"case": name, "attempt": attempt, "approved": res.status == "answered" and res.output == want, "saved_as": None,
         "why_not_saved": None, "status": res.status, "reason": res.reason[:300], "output": res.output,
         "queries": queries, "seconds": res.seconds, "cost": res.cost_usd, "calls": res.model_calls}
    if d["approved"]:
        try:
            saved.save(f"{name}-{attempt}", res, schema, "dia")
            d["saved_as"] = f"{name}-{attempt}"
        except ValueError as e:
            d["why_not_saved"] = str(e)
    return d


def compare(saved, chosen, people):
    """Run each saved answer as each person and set it beside that person's reference."""
    out = []
    with admin() as db:
        for name, saved_as in chosen.items():
            for who in people:
                got, want = saved.run(saved_as, PEOPLE[who]), reference(db, name, who)
                # no single result exists for this person: saying so is right, an answer is not
                right = got.status == "invalid" if want is None else got.status == "answered" and got.output == want
                out.append({"case": name, "who": who, "right": right, "status": got.status, "reason": got.reason[:200],
                            "got": got.output, "want": want})
    return out


def references(people):
    with admin() as db:
        return {(n, w): reference(db, n, w) for n in CASES for w in people}


def score(checks):
    return f"{sum(c['right'] for c in checks)} of {len(checks)}"


def main():
    build_db()
    with admin() as db:
        build_pictures(db)
    drafting = company_core(ClaudeCLI(CHEAP))
    saved = Saved(drafting, ADMIN)
    with ThreadPoolExecutor(5) as ex:
        drafts = list(ex.map(lambda a: draft(drafting, saved, *a), [(n, k) for n in CASES for k in range(1, DRAFTS + 1)]))
    chosen, tries = {}, {}
    for d in drafts:  # in order of attempt: the first one that can be saved is the one kept
        if d["saved_as"] and d["case"] not in chosen:
            chosen[d["case"]], tries[d["case"]] = d["saved_as"], d["attempt"]

    saved = Saved(company_core(NoModel()), ADMIN)
    repeats, seconds = {}, []
    with admin() as db:
        for name, saved_as in chosen.items():
            want, outs = reference(db, name, ASKER), []
            for _ in range(REPEATS):
                start = dt.datetime.now()
                outs.append(saved.run(saved_as, PEOPLE[ASKER]))
                seconds.append((dt.datetime.now() - start).total_seconds())
            repeats[name] = {"same": all(o.output == outs[0].output for o in outs),
                             "right": sum(o.status == "answered" and o.output == want for o in outs)}

    others = ["ben", "cho", "dia", "eli"]
    regions = compare(saved, chosen, others)
    before = references([ASKER, *others])
    with admin() as db:
        for sql in CHANGES:
            db.execute(sql)
    after = references([ASKER, *others])
    moved = [n for n in chosen if before[n, ASKER] != after[n, ASKER]]
    changed = compare(saved, chosen, [ASKER])
    changed_others = compare(saved, chosen, others)

    with admin() as db:
        db.execute("alter table orders rename column total to amount")
    broken = [{"case": n, "status": (r := saved.run(s, PEOPLE[ASKER])).status, "reason": r.reason[:200], "output": r.output}
              for n, s in chosen.items()]
    with admin() as db:
        db.execute("alter table orders rename column amount to total")

    approved = sum(d["approved"] for d in drafts)
    savable = sum(bool(d["saved_as"]) for d in drafts)
    ran = len(chosen) * REPEATS
    same = sum(r["same"] for r in repeats.values())
    right = sum(r["right"] for r in repeats.values())
    failed_clearly = sum(b["status"] == "invalid" and b["output"] is None for b in broken)
    cost = sum(d["cost"] for d in drafts)
    per_repeat = sum(seconds) / max(len(seconds), 1)
    per_draft = sum(d["seconds"] for d in drafts) / len(drafts)

    the_mark = (len(chosen) == len(CASES) and NoModel.calls == 0 and same == len(chosen) and right == ran
                and len(moved) == len(chosen) and all(c["right"] for c in changed))
    safe = all(c["right"] for c in regions + changed_others) and failed_clearly == len(chosen)
    report(8, the_mark and safe,
           f"{len(chosen)} of {len(CASES)} requests saved; {ran} repeats with {NoModel.calls} model calls, {right} right, "
           f"{same} of {len(chosen)} always the same; after changing the data {score(changed)} right for the asker. "
           f"Other people: {score(regions)} right, {score(changed_others)} after the change. Renamed column: "
           f"{failed_clearly} of {len(chosen)} failed clearly. Drafts: {approved} of {len(drafts)} approvable, "
           f"{savable} savable. A repeat took {per_repeat * 1000:.0f} ms and no money; a draft {per_draft:.1f} s "
           f"and ${cost / len(drafts):.4f}",
           pass_mark_met=the_mark, extra_checks_met=safe, tries_needed=tries, drafts=drafts, repeats=repeats,
           other_people=regions, data_changed=moved, after_change=changed, after_change_other_people=changed_others,
           renamed_column=broken, total_draft_cost=round(cost, 4))


if __name__ == "__main__":
    main()
