from __future__ import annotations

import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SECTION = "personal_agent"

DEFAULTS: dict[str, Any] = {
    "model": "claude-haiku-5-5",
    "autonomous_budget_usd": 2.0,
    "max_wakes_per_day": 24,
    "batch_window_minutes": 10,
    "max_model_calls": 3,
    "max_tool_calls": 6,
    "max_input_tokens": 10000,
    "max_output_tokens": 1000,
    "wake_deadline_seconds": 60,
    "instance_concurrency": 4,
    "rules_max_chars": 4000,
    "default_digest_time": "08:00",
    "default_timezone": "UTC",
    "include_groups": (),
    "exclude_groups": (),
}

DIGEST_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _names(value: Any) -> list[str]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list | tuple):
        return []
    cleaned = (item.strip() for item in items if isinstance(item, str))
    return list(dict.fromkeys(name for name in cleaned if name))


def setting(key: str) -> Any:
    from app.instance_config import get_value

    default = DEFAULTS[key]
    value = get_value(SECTION, key, default=default)
    if isinstance(default, tuple):
        return _names(value)
    if isinstance(default, str):
        return value.strip() if isinstance(value, str) and value.strip() else default
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    if value <= 0:
        return default
    return float(value) if isinstance(default, float) else int(value)


def feature_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("personal_artifact_agent"))


def valid_digest_time(value: object) -> bool:
    return isinstance(value, str) and DIGEST_TIME_PATTERN.match(value) is not None


def valid_timezone(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        ZoneInfo(value.strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def suggest_timezones(value: object, limit: int = 5) -> list[str]:
    from zoneinfo import available_timezones

    if not isinstance(value, str):
        return []
    needle = value.strip().lower().replace(" ", "_")
    if not needle:
        return []
    prefix, _, tail = needle.rpartition("/")
    if not tail:
        return []
    zones = sorted(z for z in available_timezones() if "/" in z)

    def last(zone: str) -> str:
        return zone.rsplit("/", 1)[1].lower()

    def in_region(zone: str) -> bool:
        return not prefix or zone.lower().startswith(prefix)

    exact = [z for z in zones if last(z) == tail]
    partial = [z for z in zones if tail in last(z) and z not in exact]
    ranked = [z for z in exact + partial if in_region(z)] + [z for z in exact + partial if not in_region(z)]
    return ranked[:limit]


def instance_digest_time() -> str:
    value = setting("default_digest_time")
    return value if valid_digest_time(value) else DEFAULTS["default_digest_time"]


def user_timezone(user_id: str) -> str | None:
    from src.repositories import personal_agent_settings_repo

    own = (personal_agent_settings_repo().get(user_id) or {}).get("timezone")
    return str(own).strip() if valid_timezone(own) else None


def instance_timezone() -> str:
    value = setting("default_timezone")
    return value if valid_timezone(value) else DEFAULTS["default_timezone"]


def include_wins() -> bool:
    from app.switches import switch_value

    return switch_value("personal_agent_group_precedence") == "include"
