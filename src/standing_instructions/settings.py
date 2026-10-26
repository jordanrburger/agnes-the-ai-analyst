from __future__ import annotations

from typing import Any

SECTION = "standing_instructions"
DEFAULT_MAX_COUNT = 30
DEFAULT_MODEL = "claude-haiku-5-5"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("standing_instructions"))


def _positive_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def max_count() -> int:
    from app.instance_config import get_value

    return _positive_int(get_value(SECTION, "max_count", default=None), DEFAULT_MAX_COUNT)


def max_chars() -> int:
    from app.instance_config import get_value
    from src.personal_agent.settings import setting

    return _positive_int(get_value(SECTION, "max_chars", default=None), int(setting("rules_max_chars")))


def extractor_model() -> str:
    from app.instance_config import get_value

    value = get_value(SECTION, "model", default=None)
    return value.strip() if isinstance(value, str) and value.strip() else DEFAULT_MODEL
