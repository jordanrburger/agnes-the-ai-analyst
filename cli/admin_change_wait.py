from __future__ import annotations

import sys
import time
from datetime import datetime
from typing import Any

import httpx

ROUTE_PREFIX = "/api/chat/admin-changes/"
POLL_SECONDS = 25
POLL_TIMEOUT_S = 35.0
DEFAULT_BUDGET_S = 100.0
PENDING_STATUS = "admin_change_pending"

_clock = time.monotonic


def pending_request_id(resp: httpx.Response) -> str | None:
    if resp.status_code != 202:
        return None
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("status") != PENDING_STATUS:
        return None
    request_id = body.get("request_id")
    return request_id if isinstance(request_id, str) and request_id else None


def is_wait_path(path: str) -> bool:
    return path.startswith(ROUTE_PREFIX)


def _expiry_label(expires_at: str | None) -> str:
    if not expires_at:
        return ""
    try:
        moment = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return f" (expires {moment.astimezone().strftime('%H:%M')})"


def keep_waiting_hint(request_id: str) -> str:
    return f"Still waiting. Run `agnes chat admin-change wait {request_id}` to keep waiting."


def wait_for(
    request_id: str,
    *,
    budget_s: float = DEFAULT_BUDGET_S,
    expires_at: str | None = None,
) -> httpx.Response | None:
    from cli.client import api_get

    print(
        f"Waiting for you to run or decline this admin change in the chat{_expiry_label(expires_at)}…",
        file=sys.stderr,
    )
    deadline = _clock() + budget_s
    while True:
        resp = api_get(f"{ROUTE_PREFIX}{request_id}?wait={POLL_SECONDS}", timeout=POLL_TIMEOUT_S)
        if pending_request_id(resp) is None:
            return resp
        if _clock() >= deadline:
            print(keep_waiting_hint(request_id), file=sys.stderr)
            return None


def held_expiry(resp: Any) -> str | None:
    try:
        body = resp.json()
    except ValueError:
        return None
    value = body.get("expires_at") if isinstance(body, dict) else None
    return value if isinstance(value, str) else None
