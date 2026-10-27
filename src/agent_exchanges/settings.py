from __future__ import annotations

from typing import Any

SWITCH = "agent_exchanges"
DISABLED_CODE = "agent_exchanges_disabled"
SUBJECT_PREFIX = "agent-thread:"
DEFAULT_MAX_TURNS_PER_THREAD = 6
DEFAULT_MAX_PER_DAY = 30
DEFAULT_MAX_CONSULTS_PER_RUN = 3
DEFAULT_WAIT_DAYS = 3
DEFAULT_CHECKIN_MINUTES = 30
CHECKIN_MAX_MINUTES = 480
DEFAULT_APPROVAL = "always"
APPROVAL_MODES = ("always", "when_needed")


def enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return use_pg() and bool(switch_value(SWITCH))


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

    return _positive_int(get_value("agent_exchanges", key, default=None), default)


def max_turns_per_thread() -> int:
    return _setting("max_turns_per_thread", DEFAULT_MAX_TURNS_PER_THREAD)


def max_per_day() -> int:
    return _setting("max_per_day", DEFAULT_MAX_PER_DAY)


def max_consults_per_run() -> int:
    return _setting("max_consults_per_run", DEFAULT_MAX_CONSULTS_PER_RUN)


def wait_days() -> int:
    return _setting("wait_days", DEFAULT_WAIT_DAYS)


def checkin_minutes() -> int:
    return _setting("checkin_minutes", DEFAULT_CHECKIN_MINUTES)


def default_approval() -> str:
    from app.instance_config import get_value

    value = str(get_value("agent_exchanges", "default_approval", default=None) or DEFAULT_APPROVAL).strip()
    return value if value in APPROVAL_MODES else DEFAULT_APPROVAL


def is_exchange_subject(subject_id: str | None) -> bool:
    return bool(subject_id) and str(subject_id).startswith(SUBJECT_PREFIX)
