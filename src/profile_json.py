from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

_EXACT_INT_LIMIT = 2**63


def _decimal(value: Decimal) -> int | float | None:
    if not value.is_finite():
        return None
    if value == value.to_integral_value() and abs(value) < _EXACT_INT_LIMIT:
        return int(value)
    as_float = float(value)
    return as_float if math.isfinite(as_float) else None


def profile_json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return _decimal(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(key): profile_json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [profile_json_safe(item) for item in value]
    if type(value).__module__ == "numpy" and hasattr(value, "item"):
        return profile_json_safe(value.item())
    raise TypeError(f"profile value of type {type(value).__name__} is not JSON serializable")
