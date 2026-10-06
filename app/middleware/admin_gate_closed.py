from __future__ import annotations

from typing import Optional

from app.auth.admin_gate import close_for_request, reset_for_request

_AUTHORIZATION = b"authorization"
_BEARER = b"bearer "


def _bearer(scope) -> Optional[str]:
    for name, value in scope.get("headers") or ():
        if name == _AUTHORIZATION and value[: len(_BEARER)].lower() == _BEARER:
            return value[len(_BEARER) :].strip().decode("latin-1")
    return None


def _closed_subject(token: str) -> Optional[str]:
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

    payload = verify_token(token)
    if not payload or payload.get(ADMIN_GATE_CLOSED_CLAIM) is not True or not payload.get("sub"):
        return None
    return str(payload["sub"])


class AdminGateClosedMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        token = _bearer(scope) if scope["type"] in ("http", "websocket") else None
        subject = _closed_subject(token) if token and token.count(".") == 2 else None
        if subject is None:
            await self.app(scope, receive, send)
            return
        reset_token = close_for_request(subject)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_for_request(reset_token)
