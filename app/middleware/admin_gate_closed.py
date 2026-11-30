from __future__ import annotations

from typing import Optional

from app.auth.admin_gate import close_for_request, open_for_request, reset_for_request

_AUTHORIZATION = b"authorization"


def _bearer(scope) -> Optional[str]:
    from app.auth.dependencies import bearer_token

    for name, value in scope.get("headers") or ():
        if name == _AUTHORIZATION:
            return bearer_token(value.decode("latin-1"))
    return None


def _closed_payload(token: str) -> Optional[dict]:
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

    payload = verify_token(token)
    if not payload or payload.get(ADMIN_GATE_CLOSED_CLAIM) is not True or not payload.get("sub"):
        return None
    return payload


def closed_subject_of(token: str) -> Optional[str]:
    payload = _closed_payload(token)
    return str(payload["sub"]) if payload else None


async def _stays_closed(payload: dict, scope) -> bool:
    from app.auth.admin_gate import CHAT_ADMIN_READ_METHODS, chat_admin_reads_open

    method = scope.get("method") or ""
    if scope["type"] != "http" or method.upper() not in CHAT_ADMIN_READ_METHODS:
        return True
    from starlette.concurrency import run_in_threadpool

    return not await run_in_threadpool(chat_admin_reads_open, payload, method)


class AdminGateClosedMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        token = _bearer(scope) if scope["type"] in ("http", "websocket") else None
        payload = _closed_payload(token) if token and token.count(".") == 2 else None
        if payload is None:
            await self.app(scope, receive, send)
            return
        if await _stays_closed(payload, scope):
            reset_token = close_for_request(str(payload["sub"]))
        else:
            reset_token = open_for_request()
        try:
            await self.app(scope, receive, send)
        finally:
            reset_for_request(reset_token)
