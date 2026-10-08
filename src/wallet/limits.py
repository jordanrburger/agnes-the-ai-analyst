from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.wallet.refusals import Refusal


@dataclass(frozen=True)
class Usage:
    settled: int
    outstanding: int


@dataclass(frozen=True)
class LimitCheck:
    name: Refusal
    limit: int
    usage: Usage


@dataclass(frozen=True)
class ReservationSettings:
    duplicate_window_s: int
    max_purchase_atomic: int
    reserved_lease_s: int


def per_purchase_checks(
    mandate: Mapping[str, Any], merchant: Mapping[str, Any] | None, max_purchase_atomic: int
) -> list[LimitCheck]:
    caps = [mandate.get("per_purchase_cap_atomic"), merchant.get("published_max_atomic") if merchant else None]
    bounded = [c for c in caps if c is not None]
    checks = [LimitCheck(Refusal.over_purchase_cap, min(bounded), Usage(0, 0))] if bounded else []
    checks.append(LimitCheck(Refusal.over_instance_ceiling, max_purchase_atomic, Usage(0, 0)))
    return checks


def first_violation(amount: int, checks: Iterable[LimitCheck]) -> Refusal | None:
    for check in checks:
        if check.usage.settled + check.usage.outstanding + amount > check.limit:
            return check.name
    return None


def _utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("window bounds need a timezone-aware datetime")
    return now.astimezone(UTC)


def day_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = _utc(now).replace(hour=0, minute=0, second=0, microsecond=0)
    end = datetime.fromordinal(start.toordinal() + 1).replace(tzinfo=UTC)
    return start, end


def month_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = _utc(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end
