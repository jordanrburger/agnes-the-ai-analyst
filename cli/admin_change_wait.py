from __future__ import annotations

import math
import sys
import time
from urllib.parse import quote

import httpx

ROUTE_PREFIX = "/api/chat/admin-changes/"
POLL_SECONDS = 25
POLL_TIMEOUT_S = 35.0
DEFAULT_BUDGET_S = 50.0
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


def parks(resp: httpx.Response) -> bool:
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("parks") is True


def parked_hint() -> str:
    return (
        "End your turn now and do not wait for it: the conversation continues once the person decides, "
        "and you are told the outcome then."
    )


def is_wait_path(path: str) -> bool:
    return path.startswith(ROUTE_PREFIX)


def keep_waiting_hint(request_id: str) -> str:
    return (
        f"Run `agnes chat admin-change wait {request_id}` to wait for the outcome; "
        "run it again while it is still waiting."
    )


def wait_for(request_id: str, *, budget_s: float = DEFAULT_BUDGET_S) -> httpx.Response | None:
    from cli.client import api_get

    print("Waiting for you to run or decline this admin change in the chat…", file=sys.stderr)
    deadline = _clock() + budget_s
    while True:
        wait = max(1, min(POLL_SECONDS, math.ceil(deadline - _clock())))
        resp = api_get(f"{ROUTE_PREFIX}{quote(request_id, safe='')}?wait={wait}", timeout=POLL_TIMEOUT_S)
        if pending_request_id(resp) is None:
            return resp
        if _clock() >= deadline:
            return None
