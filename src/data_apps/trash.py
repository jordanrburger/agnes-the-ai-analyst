from __future__ import annotations

from app.instance_config import get_value

DEFAULT_RETENTION_DAYS = 30


def retention_days() -> int:
    raw = get_value("data_apps", "trash_retention_days", default=DEFAULT_RETENTION_DAYS)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return DEFAULT_RETENTION_DAYS
    return raw
