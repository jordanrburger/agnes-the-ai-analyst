from __future__ import annotations

from typing import Any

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
    "max_messages_per_day": 10,
    "rules_max_chars": 4000,
    "include_groups": (),
    "exclude_groups": (),
    "group_precedence": "exclude",
}

CHOICES: dict[str, tuple[str, ...]] = {"group_precedence": ("exclude", "include")}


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
    if key in CHOICES:
        choice = value.strip().lower() if isinstance(value, str) else ""
        return choice if choice in CHOICES[key] else default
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
