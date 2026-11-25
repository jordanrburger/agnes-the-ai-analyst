import math
from collections.abc import Mapping
from typing import Any

BACKGROUND_RUN_BUDGET_USD = 1.0
BACKGROUND_RUN_MODEL = "claude-opus-5-5"
BACKGROUND_RUN_REASONING_EFFORT = "high"
BACKGROUND_RUN_TIME_LIMIT_SECONDS = 600
BACKGROUND_RUN_TIME_LIMIT_RANGE = (60, 3600)


def _settings() -> Mapping[str, Any]:
    from app.instance_config import get_value

    settings = get_value("chat", "copilot", default={})
    if not isinstance(settings, Mapping):
        raise TypeError("Copilot configuration must be an object")
    return settings


def background_run_budget_usd() -> float:
    value = _settings().get("background_run_budget_usd", BACKGROUND_RUN_BUDGET_USD)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("Background run budget must be a finite positive number")
    try:
        budget = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Background run budget must be a finite positive number") from exc
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("Background run budget must be a finite positive number")
    return budget


def validate_background_run_model(value: Any) -> str:
    from app.chat.copilot_policy import SUPPORTED_MODELS

    if not isinstance(value, str) or value not in SUPPORTED_MODELS:
        raise ValueError("Background run model must be one of " + ", ".join(sorted(SUPPORTED_MODELS)))
    return value


def validate_background_run_time_limit(value: Any) -> int:
    low, high = BACKGROUND_RUN_TIME_LIMIT_RANGE
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Background run time limit must be a whole number of seconds from {low} to {high}")
    if not low <= value <= high:
        raise ValueError(f"Background run time limit must be a whole number of seconds from {low} to {high}")
    return value


def background_run_model() -> str:
    return validate_background_run_model(_settings().get("background_run_model", BACKGROUND_RUN_MODEL))


def background_run_time_limit_seconds() -> int:
    return validate_background_run_time_limit(
        _settings().get("background_run_time_limit_seconds", BACKGROUND_RUN_TIME_LIMIT_SECONDS)
    )
