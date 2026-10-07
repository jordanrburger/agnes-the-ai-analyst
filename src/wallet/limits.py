from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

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
