from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.instance_config import get_value

_SPECS: dict[str, tuple[int, int, int]] = {
    "rate_limit_ru_per_minute": (1000, 60, 100000),
    "refresh_interval_hours": (2, 1, 24),
    "membership_refresh_interval_hours": (2, 1, 24),
    "max_age_hours": (24, 1, 72),
    "reconcile_interval_hours": (3, 1, 24),
    "drive_lock_wait_ms": (2000, 100, 60000),
}

REFRESH_JITTER_FRACTION = 0.2
FAILED_RETRY_BACKOFF = timedelta(minutes=10)
REQUESTED_RETRY_BACKOFF = timedelta(minutes=1)
DISPATCH_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class AccessSettings:
    rate_limit_ru_per_minute: int
    refresh_interval_hours: int
    membership_refresh_interval_hours: int
    max_age_hours: int
    reconcile_interval_hours: int


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _clamped(key: str) -> int:
    default, low, high = _SPECS[key]
    value = _as_int(get_value("sharepoint", "access", key, default=default))
    if value is None:
        return default
    return max(low, min(high, value))


def access_settings() -> AccessSettings:
    return AccessSettings(
        rate_limit_ru_per_minute=_clamped("rate_limit_ru_per_minute"),
        refresh_interval_hours=_clamped("refresh_interval_hours"),
        membership_refresh_interval_hours=_clamped("membership_refresh_interval_hours"),
        max_age_hours=_clamped("max_age_hours"),
        reconcile_interval_hours=_clamped("reconcile_interval_hours"),
    )


def drive_lock_wait_ms() -> int:
    return _clamped("drive_lock_wait_ms")


def _worst_refresh_age(refresh_interval_hours: int) -> timedelta:
    return timedelta(hours=refresh_interval_hours * (1 + REFRESH_JITTER_FRACTION)) + DISPATCH_INTERVAL


def validate_access_patch(prospective: dict) -> list[str]:
    access = prospective.get("access") if isinstance(prospective, dict) else None
    if not isinstance(access, dict):
        return []
    errors: list[str] = []
    values: dict[str, int] = {}
    for key, (default, low, high) in _SPECS.items():
        raw = access.get(key)
        if raw is None:
            values[key] = default
            continue
        value = _as_int(raw)
        if value is None:
            errors.append(f"sharepoint.access.{key} must be an integer")
            continue
        if not low <= value <= high:
            errors.append(f"sharepoint.access.{key} must be between {low} and {high}")
            continue
        values[key] = value
    max_age = values.get("max_age_hours")
    for key in ("refresh_interval_hours", "membership_refresh_interval_hours"):
        refresh = values.get(key)
        if refresh is not None and max_age is not None and _worst_refresh_age(refresh) >= timedelta(hours=max_age):
            errors.append(
                f"sharepoint.access.{key} plus its 20% jitter and the 5-minute dispatch must be less "
                "than sharepoint.access.max_age_hours"
            )
    return errors
