"""Personio webhook receiver for an HR directory source,
``POST /api/directory/sources/{name}/webhook``.

Personio is the only caller, so there is no session or PAT to require. The
delivery's HMAC-SHA256 signature over ``"{timestamp}.{raw body}"`` is the
admission control, compared in constant time against the source's webhook
signing secret (a vault row) inside the handler, before the body is parsed.
Every refusal for a source that does not exist, is not a Personio source in
webhook mode or has no signing secret answers the same ``401`` as a bad
signature, so the route never reveals which sources exist.

An accepted delivery never calls Personio inside the request: it records the
event once per body hash and enqueues a ``directory-source-event`` job keyed
by the person, which re-reads that one person from Personio's authenticated
API. A failure on our side answers ``503`` so Personio retries; a refusal
answers ``401``, ``400`` or ``413``, which Personio does not retry.
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from src.audit_helpers import log_safe
from src.directory.sources import personio_events as events
from src.directory.sources.hr import hr_settings, webhook_secret_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/directory", tags=["directory-webhooks"])

_READ_CHUNK = 32 * 1024
_REJECTION_TTL_SECONDS = 26 * 3600
_AUDIT_AT = frozenset({1, 10, 100, 1000, 10000, 100000})
_unauthorised = {"error": "invalid_signature"}


async def _bounded_body(request: Request) -> bytes:
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > events.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail={"error": "payload_too_large"})
        chunks.append(chunk)
    return b"".join(chunks)


def _note_rejection(source: str, reason: str) -> None:
    from app.coordination import coordination

    now = int(time.time())
    try:
        backend = coordination()
        backend.incr(f"directory-rejected:{source}:{now // 3600}", ttl_s=_REJECTION_TTL_SECONDS)
        in_minute = backend.incr(f"directory-rejected-minute:{source}:{now // 60}", ttl_s=120)
    except Exception:
        logger.exception("directory webhook rejection of %s could not be counted", source)
        in_minute = 1
    if in_minute not in _AUDIT_AT:
        return
    log_safe(
        user_id=None,
        action="directory.source_event_rejected",
        resource=f"directory:{source}",
        params={"source": source, "reason": reason, "rejected_this_minute": in_minute},
        result="denied",
        client_kind="system",
    )


def rejection_count(source: str, hours: int = 24) -> int:
    from app.coordination import coordination

    now = int(time.time()) // 3600
    try:
        backend = coordination()
        return sum(
            backend.incr(f"directory-rejected:{source}:{now - h}", amount=0, ttl_s=_REJECTION_TTL_SECONDS)
            for h in range(hours + 1)
        )
    except Exception:
        return 0


def _secret_for(name: str):
    from src.people.switch import people_enabled
    from src.repositories import system_secrets_repo, use_pg

    if not use_pg() or not people_enabled():
        return None, None
    settings = hr_settings(name)
    if settings is None or settings.kind != "hris:personio" or settings.delivery != "webhook":
        return None, None
    return settings, system_secrets_repo().get(webhook_secret_name(name))


def _accept(name: str, raw: bytes, headers: dict[str, str], secret: str, settings) -> dict:
    from app.worker.registry import job_max_attempts
    from src.repositories import directory_hr_repo

    key_ids = events.verify(secret, headers, raw)
    event = events.parse(raw, settings.company_id, key_ids)
    repo = directory_hr_repo()
    repo.ensure_source(name, settings.kind)
    refresh = event.event_name in events.REFRESH_EVENTS and event.person_ref is not None
    outcome = "accepted" if (refresh or event.event_name == "ping") else "ignored"
    queued = repo.accept_event(
        name,
        body_sha256=event.body_sha256,
        event_name=event.event_name,
        occurred_at=event.occurred_at,
        person_ref=event.person_ref,
        key_ids=event.key_ids,
        outcome=outcome,
        refresh=refresh,
        max_attempts=job_max_attempts("directory-source-event"),
    )
    if queued is None:
        return {"status": "duplicate"}
    log_safe(
        user_id=None,
        action="directory.source_event",
        resource=f"directory:{name}",
        params={
            "source": name,
            "event": event.event_name,
            "person": event.person_ref,
            "outcome": outcome,
            "key_ids": event.key_ids,
        },
        client_kind="system",
    )
    return {"status": outcome}


@router.post("/sources/{name}/webhook", status_code=202)
async def receive_directory_webhook(name: str, request: Request) -> Response:
    """Receive a signed Personio webhook delivery for the HR source `name`. The caller is Personio, not a person: admission is the `X-Personio-Webhook-Signature` header, an HMAC-SHA256 of `{X-Personio-Webhook-Timestamp}.{raw body}` under the source's webhook signing secret (two comma-separated entries while the secret is rotating), with a timestamp no more than 5 minutes old. The body is read to at most 256 KiB (`413` beyond), and is parsed only after the signature passed. A source that does not exist, is not a Personio source in `webhook` delivery mode or has no signing secret answers `401` like a bad signature. A malformed body after a valid signature answers `400`. An accepted delivery answers `202` and re-reads the one person in the background; the same body twice is answered `202` and counted as a duplicate; `ping` and unknown event names are accepted and not acted on. A failure on our side answers `503`, which Personio retries."""
    raw = await _bounded_body(request)
    headers = {k.lower(): v for k, v in request.headers.items()}
    settings, secret = await run_in_threadpool(_secret_for, name)
    if settings is None or not secret:
        return JSONResponse(_unauthorised, status_code=401)
    try:
        result = await run_in_threadpool(_accept, name, raw, headers, secret, settings)
    except events.EventRejected as rejected:
        await run_in_threadpool(_note_rejection, name, rejected.reason)
        body = _unauthorised if rejected.status == 401 else {"error": rejected.reason}
        return JSONResponse(body, status_code=rejected.status)
    except Exception:
        logger.exception("directory webhook for %s could not be recorded", name)
        return JSONResponse({"error": "retry"}, status_code=503)
    return JSONResponse(result, status_code=202)
