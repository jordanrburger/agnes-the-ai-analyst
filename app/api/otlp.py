from __future__ import annotations

import asyncio
import logging
import zlib

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.exc import NoResultFound, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.auth.pat_resolver import resolve_token_to_user
from src.observability.otlp_scrub import empty_export_response
from src.repositories import client_sessions_repo
from src.session_telemetry.ingest import SIGNALS, ingest
from src.session_telemetry.otlp import UndecodableBatch

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/otlp/v1", tags=["otlp"])

_MAX_BODY_BYTES = 8 * 1024 * 1024
_MAX_CONCURRENT = 8
_SLOT_WAIT_SECONDS = 5.0
_RETRY_AFTER = "5"
_PROTOBUF = "application/x-protobuf"
_slots = asyncio.Semaphore(_MAX_CONCURRENT)
_TRANSIENT = (OSError, OperationalError, PoolTimeoutError, NoResultFound)


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail={"code": "otlp_busy"}, headers={"Retry-After": _RETRY_AFTER})


async def require_otlp_principal(request: Request) -> dict:
    auth = request.headers.get("authorization") or ""
    token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    try:
        user, _reason = await run_in_threadpool(resolve_token_to_user, None, token, request, allow_telemetry_scope=True)
    except _TRANSIENT as exc:
        raise _busy() from exc
    if user is None:
        raise HTTPException(status_code=401, detail={"code": "otlp_unauthorized"})
    payload = getattr(request.state, "token_payload", None) or {}
    return {**user, "_token_id": payload.get("jti")}


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
        chunks.append(chunk)
    body = b"".join(chunks)
    if (request.headers.get("content-encoding") or "").strip().lower() != "gzip":
        return body
    try:
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = inflater.decompress(body, _MAX_BODY_BYTES + 1)
    except zlib.error as exc:
        raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc
    if len(out) > _MAX_BODY_BYTES or inflater.unconsumed_tail:
        raise HTTPException(status_code=413, detail={"code": "otlp_batch_too_large"})
    return out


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
    try:
        await asyncio.wait_for(_slots.acquire(), timeout=_SLOT_WAIT_SECONDS)
    except TimeoutError as exc:
        raise _busy() from exc
    try:
        body = await _read_body(request)
        try:
            result = await run_in_threadpool(ingest, signal, body, token_user=user, token_id=user.get("_token_id"))
        except UndecodableBatch as exc:
            raise HTTPException(status_code=400, detail={"code": "otlp_batch_undecodable"}) from exc
        except _TRANSIENT as exc:
            raise _busy() from exc
    finally:
        _slots.release()
    if result.conflicts:
        logger.warning(
            "otlp ingest: token %s sent %d session(s) owned by another account; their events were skipped",
            user.get("_token_id"),
            result.conflicts,
        )
    return Response(content=empty_export_response(signal), media_type=_PROTOBUF)
