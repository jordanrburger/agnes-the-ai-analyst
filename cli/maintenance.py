from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

MAINTENANCE_STATUSES = frozenset({502, 503, 504})
RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
WAIT_BUDGET_S = 120.0
MIN_RETRY_S = 5.0
MAX_RETRY_S = 30.0
DEFAULT_RETRY_S = 15.0

UPGRADING_MESSAGE = "The Agnes server is upgrading or restarting. Try again in a minute."
OUTCOME_UNKNOWN_NOTE = (
    "The outcome is unknown; it may already have completed — check before re-running anything that changes data."
)
WAITING_NOTICE = "Agnes server is upgrading — waiting for it to come back (up to 2 min)…"
UNAVAILABLE_WAITING_NOTICE = "Agnes server is temporarily unavailable — waiting for it to come back (up to 2 min)…"

_sleep: Callable[[float], None] = time.sleep
_clock: Callable[[], float] = time.monotonic
_wait_enabled = True


def disable_wait() -> None:
    global _wait_enabled
    _wait_enabled = False


def _header(resp: Any, name: str) -> str | None:
    headers = getattr(resp, "headers", None)
    if headers is None or not hasattr(headers, "get"):
        return None
    value = headers.get(name)
    if value is None:
        value = headers.get(name.lower())
    return value if isinstance(value, str) else None


def _json_body(resp: Any) -> tuple[bool, Any]:
    try:
        return True, resp.json()
    except (ValueError, httpx.ResponseNotRead):
        return False, None


def _status(resp: Any) -> int | None:
    status = getattr(resp, "status_code", None)
    return status if isinstance(status, int) else None


def has_upgrade_marker(resp: Any) -> bool:
    if _header(resp, "X-Agnes-Maintenance"):
        return True
    parsed, body = _json_body(resp)
    return parsed and isinstance(body, dict) and body.get("error") == "server_upgrading"


def is_maintenance_response(resp: Any) -> bool:
    if _status(resp) not in MAINTENANCE_STATUSES:
        return False
    if has_upgrade_marker(resp):
        return True
    parsed, _ = _json_body(resp)
    return not parsed


def is_retryable(method: str) -> bool:
    return method.upper() in RETRY_METHODS


def friendly_message(method: str | None, resp: Any) -> str:
    if has_upgrade_marker(resp):
        base = UPGRADING_MESSAGE
    else:
        base = f"The Agnes server is temporarily unavailable (HTTP {_status(resp)}). Try again in a minute."
    if method is not None and not is_retryable(method):
        return f"{base} {OUTCOME_UNKNOWN_NOTE}"
    return base


def retry_after_seconds(resp: Any) -> float:
    raw = _header(resp, "Retry-After")
    try:
        value = float(raw) if raw is not None else DEFAULT_RETRY_S
    except (TypeError, ValueError):
        value = DEFAULT_RETRY_S
    return max(MIN_RETRY_S, min(MAX_RETRY_S, value))


def send_with_maintenance_wait(method: str, send: Callable[[float | None], Any]) -> Any:
    deadline = _clock() + WAIT_BUDGET_S
    resp = send(None)
    if not _wait_enabled or not is_retryable(method) or not is_maintenance_response(resp):
        return resp
    notice = WAITING_NOTICE if has_upgrade_marker(resp) else UNAVAILABLE_WAITING_NOTICE
    sys.stderr.write(notice + "\n")
    sys.stderr.flush()
    last_maintenance = resp
    delay = retry_after_seconds(resp)
    while True:
        remaining = deadline - _clock()
        if remaining <= 0:
            return last_maintenance
        _sleep(min(delay, remaining))
        remaining = deadline - _clock()
        if remaining <= 0:
            return last_maintenance
        try:
            resp = send(remaining)
        except (httpx.ConnectError, httpx.TimeoutException):
            delay = MIN_RETRY_S
            continue
        if not is_maintenance_response(resp):
            return resp
        last_maintenance = resp
        delay = retry_after_seconds(resp)
