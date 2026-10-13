from __future__ import annotations

DEFAULT_MAX_PER_USER = 500
DEFAULT_OPEN_EXPIRY_DAYS = 14
DEFAULT_BACKFILL_DAYS = 30
DEFAULT_EVENTS_RETENTION_DAYS = 90
DEFAULT_FEED_SCAN_LIMIT = 1000


def feature_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("personal_artifact_agent"))


def _setting(key: str, default: int) -> int:
    from app.instance_config import get_value

    value = get_value("artifacts", "follows", key, default=default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return value


def max_per_user() -> int:
    return _setting("max_per_user", DEFAULT_MAX_PER_USER)


def open_expiry_days() -> int:
    return _setting("open_expiry_days", DEFAULT_OPEN_EXPIRY_DAYS)


def backfill_days() -> int:
    return _setting("backfill_days", DEFAULT_BACKFILL_DAYS)


def events_retention_days() -> int:
    return _setting("events_retention_days", DEFAULT_EVENTS_RETENTION_DAYS)


def feed_scan_limit() -> int:
    return _setting("feed_scan_limit", DEFAULT_FEED_SCAN_LIMIT)
