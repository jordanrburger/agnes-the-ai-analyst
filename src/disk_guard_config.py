from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from app.instance_config import get_value

DEFAULT_FLOOR_GIB = 2.0
DEFAULT_FLOOR_PCT = 10.0
DEFAULT_TRANSIENT_BACKOFF_MINUTES: tuple[int, ...] = (5, 15, 60)
DEFAULT_MAX_WAIT_MINUTES = 60
DEFAULT_ALERT_REMINDER_HOURS = 24

MAX_FLOOR_PCT = 100.0


def check_floor_gib(raw: Any) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw) or raw <= 0:
        raise ValueError("a number above 0")
    return float(raw)


def check_floor_pct(raw: Any) -> float:
    value = check_floor_gib(raw)
    if value > MAX_FLOOR_PCT:
        raise ValueError(f"a number above 0 and at most {MAX_FLOOR_PCT:g}")
    return value


def check_whole_number(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValueError("a whole number above 0")
    return raw


def check_backoff_minutes(raw: Any) -> list[int]:
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(raw, list) or not raw:
        raise ValueError("a list of whole numbers above 0")
    try:
        return [check_whole_number(int(item) if isinstance(item, str) and item.isdecimal() else item) for item in raw]
    except ValueError:
        raise ValueError("a list of whole numbers above 0") from None


CHECKS: dict[str, Callable[[Any], Any]] = {
    "floor_gib": check_floor_gib,
    "floor_pct": check_floor_pct,
    "transient_backoff_minutes": check_backoff_minutes,
    "max_wait_minutes": check_whole_number,
    "alert_reminder_hours": check_whole_number,
}


def _read(key: str, default: Any) -> Any:
    try:
        return CHECKS[key](get_value("disk_guard", key, default=default))
    except ValueError:
        return default


def floor_gib() -> float:
    return _read("floor_gib", DEFAULT_FLOOR_GIB)


def floor_pct() -> float:
    return _read("floor_pct", DEFAULT_FLOOR_PCT)


def transient_backoff_minutes() -> list[int]:
    return _read("transient_backoff_minutes", list(DEFAULT_TRANSIENT_BACKOFF_MINUTES))


def max_wait_minutes() -> int:
    return _read("max_wait_minutes", DEFAULT_MAX_WAIT_MINUTES)


def alert_reminder_hours() -> int:
    return _read("alert_reminder_hours", DEFAULT_ALERT_REMINDER_HOURS)
