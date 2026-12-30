"""Claim 11: could hosting this earn money? AI cost is measured; the other costs are stated assumptions."""
import json
import os

from proofs.report import OUT, report

with open(os.path.join(OUT, "claim_2.json")) as f:
    measured = json.load(f)["cost_per_request"]  # dollars, at the list price of the low-cost model

PRICE = 59.0  # a month for one workspace: the entry price of Dify Cloud, read in a search summary, Dec 2026
REQUESTS = 1000  # a month for one customer
SERVER = 14.0  # a month: what Elestio charges the public for a small managed server, so our own cost should be lower
PAYMENT_FEES = 0.03 * PRICE + 0.30
SUPPORT_HOUR = 40.0  # assumption: what one hour of support costs
INCOME_GOAL = 3000.0  # assumption: a month, for one person


def left_over(ai_cost, support_minutes):
    return PRICE - PAYMENT_FEES - SERVER - ai_cost - SUPPORT_HOUR * support_minutes / 60


ai = measured * REQUESTS
rows = {}
for label, factor in {"as measured": 1, "10 times dearer (long documents, larger model)": 10, "30 times dearer": 30}.items():
    rows[label] = {"ai_cost": round(ai * factor, 2), "share_of_price": round(ai * factor / PRICE, 3),
                   **{f"left_with_{m}_min_support": round(left_over(ai * factor, m), 2) for m in (0, 15, 60)}}
usual = left_over(ai, 15)
customers = INCOME_GOAL / usual
report("11", ai / PRICE < .30,
       f"AI cost ${ai:.2f} a month for {REQUESTS} requests, {ai / PRICE:.1%} of a ${PRICE:.0f} price. With a server, fees and 15 minutes of support, ${usual:.0f} is left per customer; "
       f"about {customers:.0f} paying customers would make ${INCOME_GOAL:.0f} a month. One hour of support per customer leaves ${left_over(ai, 60):.0f}",
       scenarios=rows, assumptions={"price": PRICE, "server": SERVER, "support_hour": SUPPORT_HOUR, "payment_fees": round(PAYMENT_FEES, 2)})
for k, v in rows.items():
    print("  ", k, v)
