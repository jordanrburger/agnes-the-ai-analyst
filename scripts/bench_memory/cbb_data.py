from __future__ import annotations

import csv
import io
import random
from collections.abc import Callable
from datetime import date, timedelta

REGIONS = ("North", "South", "East", "West", "Central")
STORES = tuple(range(1, 13))
PRODUCTS = ("tent", "sleeping bag", "stove", "boots", "rain jacket", "backpack", "headlamp", "trekking poles")
START = date(2025, 9, 1)
DAYS = 210


def _day(rng: random.Random) -> date:
    return START + timedelta(days=rng.randrange(DAYS))


def _customers(rng: random.Random) -> list[dict]:
    return [
        {
            "customer_id": i,
            "home_store_id": rng.choice(STORES),
            "home_store_region": rng.choice(REGIONS),
            "shipping_region": rng.choice(REGIONS),
            "signup_date": _day(rng).isoformat(),
            "vip": rng.random() < 0.08,
        }
        for i in range(1, 401)
    ]


def _orders(rng: random.Random) -> list[dict]:
    rows = []
    for i in range(1, 1501):
        placed = _day(rng)
        channel = rng.choice(("online", "online", "store", "wholesale"))
        status = rng.choices(("shipped", "delivered", "N/A", "processing"), weights=(30, 55, 6, 9))[0]
        rows.append(
            {
                "order_id": i,
                "customer_id": rng.randint(1, 400),
                "store_id": rng.choice(STORES),
                "channel": channel,
                "order_date": placed.isoformat(),
                "ship_date": (placed + timedelta(days=rng.randint(0, 4))).isoformat() if channel == "online" else "",
                "status": status,
                "discount_code": rng.choices(("", "SPRING10", "STAFF"), weights=(80, 14, 6))[0],
                "net_amount": round(rng.uniform(15, 420), 2),
            }
        )
    return rows


def _subscriptions(rng: random.Random) -> list[dict]:
    return [
        {
            "subscription_id": i,
            "customer_id": rng.randint(1, 400),
            "tier": rng.choice(("Trail", "Summit", "Expedition")),
            "status": rng.choices(("active", "paused", "cancelled", "trial"), weights=(60, 12, 20, 8))[0],
            "is_gift": rng.random() < 0.1,
            "start_date": _day(rng).isoformat(),
            "monthly_fee": rng.choice((9.0, 15.0, 25.0)),
        }
        for i in range(1, 301)
    ]


def _returns(rng: random.Random) -> list[dict]:
    return [
        {
            "return_id": i,
            "order_id": rng.randint(1, 1500),
            "return_date": _day(rng).isoformat(),
            "units": rng.randint(1, 3),
            "return_type": rng.choices(("return", "exchange"), weights=(78, 22))[0],
            "refund_amount": round(rng.uniform(10, 900), 2),
        }
        for i in range(1, 251)
    ]


def _inventory(rng: random.Random) -> list[dict]:
    sundays = [START + timedelta(days=(6 - START.weekday()) % 7 + 7 * w) for w in range(DAYS // 7)]
    return [
        {"snapshot_date": sunday.isoformat(), "store_id": store, "product": product, "units": rng.randint(0, 60)}
        for sunday in sundays[-8:]
        for store in STORES[:6]
        for product in PRODUCTS
    ]


def _payroll(rng: random.Random) -> list[dict]:
    rows = []
    for period in ("2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03"):
        for employee in range(1, 61):
            gross = round(rng.uniform(2400, 5200), 2)
            rows.append(
                {
                    "pay_period": period,
                    "employee_id": employee,
                    "dept": "WHS" if employee % 5 == 0 else "RTL",
                    "gross_wages": gross,
                    "employer_tax": round(gross * 0.0765, 2),
                }
            )
    return rows


def _staffing(rng: random.Random) -> list[dict]:
    rows = []
    for week in range(1, 9):
        for associate in range(1, 41):
            bench = rng.random() < 0.1
            rows.append(
                {
                    "week": week,
                    "associate_id": associate,
                    "store_id": STORES[associate % len(STORES)],
                    "scheduled_minutes": 0 if bench or rng.random() < 0.05 else rng.choice((1200, 1800, 2400)),
                    "is_bench": bench,
                }
            )
    return rows


GENERATORS: dict[str, Callable[[random.Random], list[dict]]] = {
    "customers": _customers,
    "orders": _orders,
    "subscriptions": _subscriptions,
    "returns": _returns,
    "inventory": _inventory,
    "payroll": _payroll,
    "staffing_assignments": _staffing,
}


def generate(dataset: str, seed: int) -> str:
    rows = GENERATORS[dataset](random.Random(f"{seed}:{dataset}"))
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()
