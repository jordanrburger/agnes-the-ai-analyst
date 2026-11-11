from __future__ import annotations

import math
from typing import Any

DEFAULT_FLOOR_GIB = 2.0
DEFAULT_FLOOR_PCT = 10.0
DEFAULT_TRANSIENT_BACKOFF_MINUTES: tuple[int, ...] = (5, 15, 60)
DEFAULT_MAX_WAIT_MINUTES = 60
DEFAULT_ALERT_REMINDER_HOURS = 24

MAX_FLOOR_PCT = 100.0


def _positive_number(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    if not math.isfinite(raw) or raw <= 0:
        return None
    return float(raw)


def _positive_int(raw: Any) -> int | None:
    value = _positive_number(raw)
    if value is None or value != int(value):
        return None
    return int(value)


def parse_backoff_minutes(raw: Any) -> list[int] | None:
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    if not isinstance(raw, list) or not raw:
        return None
    minutes: list[int] = []
    for item in raw:
        if isinstance(item, str) and item.strip().isdecimal():
            item = int(item)
        value = _positive_int(item)
        if value is None:
            return None
        minutes.append(value)
    return minutes


def floor_gib() -> float:
    from app.instance_config import get_value

    return _positive_number(get_value("disk_guard", "floor_gib", default=DEFAULT_FLOOR_GIB)) or DEFAULT_FLOOR_GIB


def floor_pct() -> float:
    from app.instance_config import get_value

    value = _positive_number(get_value("disk_guard", "floor_pct", default=DEFAULT_FLOOR_PCT))
    if value is None or value > MAX_FLOOR_PCT:
        return DEFAULT_FLOOR_PCT
    return value


def transient_backoff_minutes() -> list[int]:
    from app.instance_config import get_value

    parsed = parse_backoff_minutes(
        get_value("disk_guard", "transient_backoff_minutes", default=list(DEFAULT_TRANSIENT_BACKOFF_MINUTES))
    )
    return parsed or list(DEFAULT_TRANSIENT_BACKOFF_MINUTES)


def max_wait_minutes() -> int:
    from app.instance_config import get_value

    return _positive_int(get_value("disk_guard", "max_wait_minutes", default=DEFAULT_MAX_WAIT_MINUTES)) or (
        DEFAULT_MAX_WAIT_MINUTES
    )


def alert_reminder_hours() -> int:
    from app.instance_config import get_value

    return _positive_int(get_value("disk_guard", "alert_reminder_hours", default=DEFAULT_ALERT_REMINDER_HOURS)) or (
        DEFAULT_ALERT_REMINDER_HOURS
    )
