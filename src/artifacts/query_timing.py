from __future__ import annotations

import time
from typing import Any

SUCCEEDED = "succeeded"
FAILED = "failed"
STATUSES = (SUCCEEDED, FAILED)
FIELDS = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")

_clock = time.monotonic


def start() -> float:
    return _clock()


def elapsed_ms(started: float) -> int:
    return max(0, int(round((_clock() - started) * 1000)))


def _ms(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def of(source: Any) -> dict[str, Any]:
    found = source if isinstance(source, dict) else {}
    status = found.get("last_attempt_status")
    return {
        "result_duration_ms": _ms(found.get("result_duration_ms")),
        "last_attempt_duration_ms": _ms(found.get("last_attempt_duration_ms")),
        "last_attempt_status": status if status in STATUSES else None,
    }


def succeeded(entry: dict, attempt: str | None) -> bool:
    return not entry.get("error") and attempt is not None and entry.get("refreshed_at") == attempt


def stamped(entry: dict, started: float, attempt: str | None) -> dict:
    return stamped_ms(entry, elapsed_ms(started), attempt)


def stamped_ms(entry: dict, took: int, attempt: str | None) -> dict:
    if succeeded(entry, attempt):
        return {
            **entry,
            "result_duration_ms": took,
            "last_attempt_duration_ms": took,
            "last_attempt_status": SUCCEEDED,
        }
    return {
        **entry,
        "result_duration_ms": _ms(entry.get("result_duration_ms")),
        "last_attempt_duration_ms": took,
        "last_attempt_status": FAILED,
    }


def failed_attempt(entry: Any) -> dict[str, Any]:
    found = of(entry)
    if found["last_attempt_status"] is None:
        return {}
    return {"last_attempt_duration_ms": found["last_attempt_duration_ms"], "last_attempt_status": FAILED}
