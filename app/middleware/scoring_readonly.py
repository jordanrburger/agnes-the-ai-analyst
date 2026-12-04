from __future__ import annotations

import json

from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection

from app.auth.scoring_identity import (
    REFUSAL_CODE,
    REFUSAL_DETAIL,
    ScoringBinding,
    binding_from_claims,
    request_allowed,
    reset_active_binding,
    set_active_binding,
    stash_on_scope,
)
from app.middleware.view_as_readonly import routed_path
from src.brain_testing.context import bind_test_run

_REFUSED_BODY = json.dumps({"error": REFUSAL_CODE, "detail": REFUSAL_DETAIL}).encode()
_AUTHORIZATION = b"authorization"
_COOKIE = b"cookie"
_COOKIE_NEEDLE = b"access_token="


def _credential(scope) -> str | None:
    from app.auth.dependencies import bearer_token

    cookie_present = False
    for name, value in scope.get("headers") or ():
        if name == _AUTHORIZATION:
            token = bearer_token(value.decode("latin-1"))
            if token:
                return token
        elif name == _COOKIE and _COOKIE_NEEDLE in value:
            cookie_present = True
    if not cookie_present:
        return None
    return HTTPConnection(scope).cookies.get("access_token") or None


def _binding(scope) -> ScoringBinding | None:
    token = _credential(scope)
    if not token or token.count(".") != 2:
        return None
    from app.auth.jwt import verify_token

    payload = verify_token(token)
    return binding_from_claims(payload) if payload else None


def _record_refusal(binding: ScoringBinding, method: str, path: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        action="brain_score.request_refused",
        user_id=binding.initiator_user_id,
        params={
            "run": binding.run_id,
            "attempt": binding.attempt_id,
            "persona": binding.acting_user_id,
            "method": method,
            "path": path[:300],
        },
        result="denied",
    )


def _has_test_data(run_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, brain_test_data_repo

    try:
        data = brain_test_data_repo().get(run_id)
    except RequiresPostgresBackend:
        return False
    return data is not None and data.get("deleted_at") is None


class ScoringReadOnlyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        binding = _binding(scope)
        if binding is None:
            await self.app(scope, receive, send)
            return
        path = routed_path(scope)
        if scope["type"] == "websocket":
            await run_in_threadpool(_record_refusal, binding, "WEBSOCKET", path)
            await send({"type": "websocket.close", "code": 1008})
            return
        method = scope.get("method") or ""
        if not request_allowed(method, path):
            await run_in_threadpool(_record_refusal, binding, method, path)
            await self._refuse(send)
            return
        stash_on_scope(scope, binding)
        token = set_active_binding(binding)
        try:
            if await run_in_threadpool(_has_test_data, binding.run_id):
                with bind_test_run(binding.run_id):
                    await self.app(scope, receive, send)
            else:
                await self.app(scope, receive, send)
        finally:
            reset_active_binding(token)

    @staticmethod
    async def _refuse(send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(_REFUSED_BODY)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": _REFUSED_BODY})
