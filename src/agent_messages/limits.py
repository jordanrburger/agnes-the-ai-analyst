from __future__ import annotations

DEFAULT_MAX_PER_HOUR = 20
DEFAULT_MAX_DEPTH = 4


def _positive(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return value


def max_per_hour() -> int:
    from app.instance_config import get_value

    return _positive(get_value("agent_messages", "max_per_hour", default=DEFAULT_MAX_PER_HOUR), DEFAULT_MAX_PER_HOUR)


def max_depth() -> int:
    from app.instance_config import get_value

    return _positive(get_value("agent_messages", "max_depth", default=DEFAULT_MAX_DEPTH), DEFAULT_MAX_DEPTH)
