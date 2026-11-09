import math
from collections.abc import Mapping


def background_run_budget_usd() -> float:
    from app.instance_config import get_value

    settings = get_value("chat", "copilot", default={})
    if not isinstance(settings, Mapping):
        raise TypeError("Copilot configuration must be an object")
    value = settings.get("background_run_budget_usd", 0.25)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("Background run budget must be a finite positive number")
    try:
        budget = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Background run budget must be a finite positive number") from exc
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("Background run budget must be a finite positive number")
    return budget
