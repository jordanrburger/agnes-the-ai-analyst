from __future__ import annotations

from datetime import timedelta
from typing import Any

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_AFTER_MINUTES = 30


def _positive_int(value: Any, default: int) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def max_attempts() -> int:
    from app.instance_config import get_value

    return _positive_int(get_value("autonomous_agent", "task_max_attempts", default=None), DEFAULT_MAX_ATTEMPTS)


def retry_after() -> timedelta:
    from app.instance_config import get_value

    minutes = _positive_int(
        get_value("autonomous_agent", "task_retry_after_minutes", default=None), DEFAULT_RETRY_AFTER_MINUTES
    )
    return timedelta(minutes=minutes)
