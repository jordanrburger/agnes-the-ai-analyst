from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request
from fastapi.responses import Response
from fastapi.routing import APIRoute

from app.auth.jwt import verify_token_allow_expired
from src.session_telemetry.inbox import InboxFull
from src.session_telemetry.ledger import RequestTimings, record_outcome, record_rejected_token

REFUSAL_ATTRIBUTE = "otlp_refusal"
TIMINGS_ATTRIBUTE = "otlp_timings"
CLIENT_LEFT_ATTRIBUTE = "otlp_client_left"
WATCHER_ATTRIBUTE = "otlp_client_watcher"


def request_timings(request: Request) -> RequestTimings:
    timings = getattr(request.state, TIMINGS_ATTRIBUTE, None)
    return timings if timings is not None else RequestTimings()


def classify(exc: HTTPException) -> str:
    code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
    if exc.status_code == 401:
        return "unauthorized"
    if code == "otlp_unknown_signal":
        return "unknown_signal"
    if exc.status_code == 413:
        return "too_large"
    if exc.status_code == 415:
        return "unsupported_media_type"
    if code == "otlp_client_disconnected":
        return "client_gone_lost"
    if code == "otlp_batch_undecodable":
        return "undecodable"
    if code == "otlp_busy":
        cause = exc.__cause__
        if isinstance(cause, InboxFull):
            return "inbox_full"
        return "busy" if cause is None or isinstance(cause, TimeoutError) else "db_unavailable"
    return "failed"


def _count_refused_token(request: Request) -> None:
    authorization = request.headers.get("authorization") or ""
    token = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
    if not token:
        record_rejected_token(None, None, "no_token")
        return
    payload = verify_token_allow_expired(token) or {}
    fallback = "not_account_credential" if payload else "invalid_token"
    reason = getattr(request.state, REFUSAL_ATTRIBUTE, None) or fallback
    record_rejected_token(payload.get("jti"), payload.get("sub"), reason)


async def _wait_for_client_to_leave(request: Request) -> None:
    try:
        while True:
            message = await request.receive()
            if message["type"] == "http.disconnect":
                setattr(request.state, CLIENT_LEFT_ATTRIBUTE, True)
                return
    except Exception:  # noqa: BLE001
        return


def watch_client(request: Request) -> None:
    setattr(request.state, WATCHER_ATTRIBUTE, asyncio.create_task(_wait_for_client_to_leave(request)))


async def _client_left(request: Request) -> bool:
    watcher = getattr(request.state, WATCHER_ATTRIBUTE, None)
    if watcher is None:
        return False
    await asyncio.sleep(0)
    watcher.cancel()
    return bool(getattr(request.state, CLIENT_LEFT_ATTRIBUTE, False))


def _stop_watching(request: Request) -> None:
    watcher = getattr(request.state, WATCHER_ATTRIBUTE, None)
    if watcher is not None:
        watcher.cancel()


class CountedRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def counted(request: Request) -> Response:
            timings = RequestTimings()
            setattr(request.state, TIMINGS_ATTRIBUTE, timings)
            signal = request.path_params.get("signal")
            try:
                response = await handler(request)
            except HTTPException as exc:
                _stop_watching(request)
                outcome = classify(exc)
                record_outcome(signal, outcome, timings)
                if outcome == "unauthorized":
                    _count_refused_token(request)
                raise
            except asyncio.CancelledError:
                _stop_watching(request)
                record_outcome(signal, "client_gone_lost", timings)
                raise
            except Exception:
                _stop_watching(request)
                record_outcome(signal, "failed", timings)
                raise
            record_outcome(signal, "client_gone_stored" if await _client_left(request) else "accepted", timings)
            return response

        return counted
