from __future__ import annotations

from typing import Any

SWITCH = "agent_handoffs"
CHAINS_SWITCH = "agent_handoff_chains"
DISABLED_CODE = "agent_handoffs_disabled"
CHAINS_DISABLED_CODE = "agent_handoff_chains_disabled"
SUBJECT_PREFIX = "handoff:"
WAIT_SUBJECT_PREFIX = "handoff-wait:"
DEFAULT_MAX_OPEN = 3
DEFAULT_MAX_PER_DAY = 20
DEFAULT_WAIT_HOURS = 12
DEFAULT_MAX_CHAIN = 5


def enabled() -> bool:
    from app.agent_autonomy import autonomous_agent_enabled
    from app.switches import switch_value
    from src.repositories import use_pg

    return use_pg() and bool(switch_value(SWITCH)) and autonomous_agent_enabled()


def chains_enabled() -> bool:
    from app.switches import switch_value

    return enabled() and bool(switch_value(CHAINS_SWITCH))


def _positive_int(value: Any, default: int) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _setting(key: str, default: int) -> int:
    from app.instance_config import get_value

    return _positive_int(get_value("agent_handoffs", key, default=None), default)


def max_open() -> int:
    return _setting("max_open", DEFAULT_MAX_OPEN)


def max_per_day() -> int:
    return _setting("max_per_day", DEFAULT_MAX_PER_DAY)


def wait_hours() -> int:
    return _setting("wait_hours", DEFAULT_WAIT_HOURS)


def max_chain() -> int:
    return max(2, _setting("max_chain", DEFAULT_MAX_CHAIN))


def handoff_id_of(subject_id: str | None) -> str | None:
    return str(subject_id)[len(SUBJECT_PREFIX) :] if is_handoff_subject(subject_id) else None


def is_handoff_subject(subject_id: str | None) -> bool:
    return bool(subject_id) and str(subject_id).startswith(SUBJECT_PREFIX)
