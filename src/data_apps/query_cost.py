from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.data_apps.identity import data_identity_of

TIB = 1024**4
DEFAULT_USD_PER_TIB = 6.25

PERIODS: dict[str, tuple[int, int]] = {
    "today": (0, 1),
    "yesterday": (1, 0),
    "last_7_days": (6, 1),
    "last_30_days": (29, 1),
    "last_90_days": (89, 1),
}
DEFAULT_PERIOD = "last_7_days"
MAX_USERS_LISTED = 50


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("data_app_query_cost"))


def usd_per_tib() -> float:
    from app.instance_config import get_value

    value = get_value("features", "data_app_query_cost_usd_per_tib", default=DEFAULT_USD_PER_TIB)
    try:
        price = float(value)
    except (TypeError, ValueError):
        return DEFAULT_USD_PER_TIB
    return price if price >= 0 else DEFAULT_USD_PER_TIB


def _window(period: str, today: date) -> tuple[date, date]:
    back, forward = PERIODS[period]
    return today - timedelta(days=back), today + timedelta(days=forward)


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _named(user_id: str | None) -> dict[str, Any]:
    from src.repositories import users_repo

    if not user_id:
        return {"user_id": "", "name": "Unknown", "email": None}
    user = users_repo().get_by_id(user_id) or {}
    return {
        "user_id": user_id,
        "name": user.get("name") or user.get("email") or user_id,
        "email": user.get("email"),
    }


def _spend(bytes_billed: int, price: float) -> float:
    return round(bytes_billed / TIB * price, 4)


def build_report(row: Mapping[str, Any], period: str) -> dict[str, Any]:
    from src.repositories import audit_repo

    today = datetime.now(UTC).date()
    first, end = _window(period, today)
    entries = audit_repo().data_app_query_totals(row["slug"], _midnight(first), _midnight(end))
    price = usd_per_tib()

    by_day: dict[date, dict[str, int]] = {}
    by_user: dict[str | None, dict[str, int]] = {}
    totals = {"queries": 0, "failed": 0, "bytes_scanned": 0, "bytes_billed": 0, "duration_ms": 0}
    for entry in entries:
        day = entry["day"]
        bucket = by_day.setdefault(day, {"queries": 0, "bytes_billed": 0, "duration_ms": 0})
        bucket["queries"] += entry["calls"]
        bucket["bytes_billed"] += entry["bytes_billed"]
        bucket["duration_ms"] += entry["duration_ms"]
        person = by_user.setdefault(
            entry["user_id"], {"queries": 0, "bytes_scanned": 0, "bytes_billed": 0, "duration_ms": 0}
        )
        person["queries"] += entry["calls"]
        person["bytes_scanned"] += entry["bytes_scanned"]
        person["bytes_billed"] += entry["bytes_billed"]
        person["duration_ms"] += entry["duration_ms"]
        totals["queries"] += entry["calls"]
        totals["failed"] += entry["failed"]
        totals["bytes_scanned"] += entry["bytes_scanned"]
        totals["bytes_billed"] += entry["bytes_billed"]
        totals["duration_ms"] += entry["duration_ms"]

    daily = []
    day = first
    while day < end:
        found = by_day.get(day, {"queries": 0, "bytes_billed": 0, "duration_ms": 0})
        daily.append({"day": day.isoformat(), **found, "spend_usd": _spend(found["bytes_billed"], price)})
        day += timedelta(days=1)

    ranked = sorted(by_user.items(), key=lambda item: (-item[1]["bytes_billed"], -item[1]["duration_ms"], -item[1]["queries"]))
    people = []
    for user_id, figures in ranked[:MAX_USERS_LISTED]:
        measure = "bytes_billed" if totals["bytes_billed"] else "duration_ms"
        share = figures[measure] / totals[measure] if totals[measure] else 0.0
        people.append(
            {
                **_named(user_id),
                **figures,
                "spend_usd": _spend(figures["bytes_billed"], price),
                "share": round(share, 4),
            }
        )

    return {
        "slug": row["slug"],
        "period": period,
        "since": first.isoformat(),
        "until": (end - timedelta(days=1)).isoformat(),
        "data_identity": data_identity_of(row),
        "usd_per_tib": price,
        "summary": {**totals, "people": len(by_user), "spend_usd": _spend(totals["bytes_billed"], price)},
        "daily": daily,
        "by_user": people,
    }
