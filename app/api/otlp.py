from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.exc import NoResultFound, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.requests import ClientDisconnect

from app.api.otlp_outcomes import REFUSAL_ATTRIBUTE, CountedRoute, request_timings, usable_bearer, watch_client
from app.auth.pat_resolver import TELEMETRY_SCOPE, resolve_token_to_user
from app.worker.kinds_brain_fast_path import enqueue_telemetry_fast_path
from app.worker.kinds_client_session_projection import enqueue_projections
from src.observability.otlp_scrub import empty_export_response
from src.repositories import client_sessions_repo
from src.session_telemetry.folder import parse_fingerprint
from src.session_telemetry.inbox import (
    MAX_BODY_BYTES,
    BatchTooLarge,
    InboxFull,
    accept,
    inflate_gzip,
    store_first_enabled,
)
from src.session_telemetry.ingest import SIGNALS, ingest
from src.session_telemetry.ledger import RequestTimings
from src.session_telemetry.otlp import UndecodableBatch

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/otlp/v1", tags=["otlp"], route_class=CountedRoute)

_MAX_BODY_BYTES = MAX_BODY_BYTES
_MAX_CONCURRENT = 8
_SLOT_WAIT_SECONDS = 4.0
_RETRY_AFTER = "1"
_PROTOBUF = "application/x-protobuf"
_slots = asyncio.Semaphore(_MAX_CONCURRENT)
_TRANSIENT = (OSError, OperationalError, PoolTimeoutError, NoResultFound)


_RESTRICTED_PAT_SCOPE_PREFIXES = ("data-app",)
_RESTRICTED_PAT_SCOPES = frozenset({"chat", "mcp-oauth"})
_SUB_CREDENTIAL_CLAIMS = ("chat_session_id", "agent_id")


def _is_account_credential(payload: dict, user: object) -> bool:
    if not isinstance(user, dict) or any(payload.get(claim) for claim in _SUB_CREDENTIAL_CLAIMS):
        return False
    scope = payload.get("scope") or ""
    if payload.get("typ") == "session":
        return not scope
    if payload.get("typ") == "pat":
        return (
            scope == TELEMETRY_SCOPE
            or scope not in _RESTRICTED_PAT_SCOPES
            and not scope.startswith(_RESTRICTED_PAT_SCOPE_PREFIXES)
        )
    return False


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail={"code": "otlp_busy"}, headers={"Retry-After": _RETRY_AFTER})


async def require_otlp_principal(request: Request) -> dict:
    token = usable_bearer(request.headers.get("authorization"))
    if not token:
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    try:
        user, reason = await run_in_threadpool(resolve_token_to_user, None, token, request, allow_telemetry_scope=True)
    except _TRANSIENT as exc:
        raise _busy() from exc
    payload = getattr(request.state, "token_payload", None) or {}
    if user is None or not _is_account_credential(payload, user):
        setattr(request.state, REFUSAL_ATTRIBUTE, reason)
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    return {**user, "_token_id": payload.get("jti")}


async def _read_body(request: Request, *, inflate: bool = True) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    chunks, size = [], 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > _MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
            chunks.append(chunk)
    except ClientDisconnect as exc:
        logger.warning(
            "otlp ingest: client left before the body of %s arrived (%s of %s declared bytes read)",
            request.url.path,
            size,
            declared or "?",
        )
        raise HTTPException(status_code=400, detail={"code": "otlp_client_disconnected"}) from exc
    body = b"".join(chunks)
    if not inflate or not _gzipped(request):
        return body
    return _inflate(body)


def _gzipped(request: Request) -> bool:
    return (request.headers.get("content-encoding") or "").strip().lower() == "gzip"


def _inflate(data: bytes) -> bytes:
    try:
        return inflate_gzip(data, _MAX_BODY_BYTES)
    except BatchTooLarge as exc:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"}) from exc
    except UndecodableBatch as exc:
        raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc


def _validate_store_first_gzip_size(data: bytes) -> None:
    try:
        inflate_gzip(data, _MAX_BODY_BYTES)
    except BatchTooLarge as exc:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"}) from exc
    except UndecodableBatch:
        return


async def _store_first(signal: str, request: Request, user: dict, timings: RequestTimings) -> None:
    body = await _read_body(request, inflate=False)
    if _gzipped(request):
        await run_in_threadpool(_validate_store_first_gzip_size, body)
    watch_client(request)
    if signal == "metrics":
        return
    try:
        await run_in_threadpool(
            timings.timed(accept),
            signal,
            body,
            user_id=user["id"],
            token_id=user.get("_token_id"),
            folder=parse_fingerprint(request.headers.get("x-agnes-folder")),
            gzipped=_gzipped(request),
        )
    except (InboxFull, *_TRANSIENT) as exc:
        raise _busy() from exc


@router.post(
    "/{signal}",
    response_class=Response,
    responses={200: {"content": {"application/x-protobuf": {}}, "description": "OTLP export response"}},
)
async def receive(signal: str, request: Request, user: dict = Depends(require_otlp_principal)) -> Response:
    """Receive one OTLP/HTTP protobuf export request (logs, traces or metrics) from Claude Code or Codex."""
    if signal not in SIGNALS:
        raise HTTPException(status_code=404, detail={"code": "otlp_unknown_signal"})
    if not (request.headers.get("content-type") or "").lower().startswith(_PROTOBUF):
        raise HTTPException(status_code=415, detail={"code": "otlp_protobuf_only"})
    client_sessions_repo()
    store_first = store_first_enabled()
    timings = request_timings(request)
    timings.queueing()
    try:
        await asyncio.wait_for(_slots.acquire(), timeout=_SLOT_WAIT_SECONDS)
    except TimeoutError as exc:
        raise _busy() from exc
    timings.slot_held()
    try:
        if store_first:
            await _store_first(signal, request, user, timings)
            return Response(content=empty_export_response(signal), media_type=_PROTOBUF)
        body = await _read_body(request)
        watch_client(request)
        try:
            result = await run_in_threadpool(
                timings.timed(ingest),
                signal,
                body,
                token_user=user,
                token_id=user.get("_token_id"),
                folder=parse_fingerprint(request.headers.get("x-agnes-folder")),
            )
        except UndecodableBatch as exc:
            raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc
        except _TRANSIENT as exc:
            raise _busy() from exc
    finally:
        _slots.release()
        timings.slot_released()
    if result.changed_sessions:
        await run_in_threadpool(enqueue_projections, result.changed_sessions, paced=True)
        await run_in_threadpool(enqueue_telemetry_fast_path, result.changed_sessions)
    if result.conflicts:
        logger.warning(
            "otlp ingest: token %s sent %d session(s) owned by another account; their events were skipped",
            user.get("_token_id"),
            result.conflicts,
        )
    return Response(content=empty_export_response(signal), media_type=_PROTOBUF)
