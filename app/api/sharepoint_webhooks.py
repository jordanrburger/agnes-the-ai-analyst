"""Microsoft Graph change-notification receiver for SharePoint connections —
``POST /api/webhooks/sharepoint/{connection_id}``.

Without this route Agnes only learns about a SharePoint change through the
scheduled sweep (``extraction.schedule`` -> ``POST /api/admin/sharepoint/
extraction/run-due``, see ``app/api/admin_sharepoint.py``). This module is
the LISTENER half of the near-real-time path: it answers the two calls
Graph makes against a subscription. The other half — creating, renewing and
deleting those subscriptions — was the retired external producer's
``subscriptions.py`` and now lives inside Agnes at
``connectors/sharepoint/subscriptions.py``, driven by ``POST /api/admin/
sharepoint/connections/{connection_id}/subscriptions/ensure`` and a daily
renewal sweep. That module supplies the ``clientState`` this route verifies
(the secret ``POST /api/admin/sharepoint/connections/{connection_id}/
webhook`` mints) and points Graph at this exact URL, which is also why
creating a subscription is refused while THIS route's feature flag is off.

Two request shapes, both ``POST`` to the same route (Graph's own contract):

- **Validation handshake** — a ``?validationToken=`` query param is present
  (sent when a subscription is created/renewed). Echo it back verbatim as
  ``text/plain`` within Graph's 10-second window; no side effects, no body
  parsing, no connection lookup.
- **Notification delivery** — a JSON body ``{"value": [{..., "clientState":
  "..."}]}``. Every element's ``clientState`` is verified in CONSTANT TIME
  (``hmac.compare_digest``) against this connection's own ``config.
  webhook_secret`` (minted by the admin endpoint above). A mismatch is
  dropped SILENTLY — the response is ``202`` regardless of whether the
  connection exists, the secret is configured, or any notification
  verified, so this public route is never an existence/secret oracle
  (security playbook §"filesystem paths"/"never an oracle" class of rule,
  applied here to connection existence rather than a path).

Feature-gated by the single ``sharepoint`` switch (default OFF) via
:func:`app.auth.access.require_sharepoint_enabled` — the whole router 404s
when off, same "surface doesn't exist" posture as ``app/api/graph.py``. This
is deliberately the ONLY gate: Graph is the caller, so there is no
session/PAT to require, and admission control is the per-notification
``clientState`` check above, not a ``Depends`` chain.
"""

from __future__ import annotations

import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect

from app.auth.access import require_sharepoint_enabled
from connectors.sharepoint import change_scope
from connectors.sharepoint.access.gates import content_managed_drives
from connectors.sharepoint.access.webhook_route import dispatch_generation, partition_by_management, route_directory
from connectors.sharepoint.webhook_secret import webhook_secret
from src.audit_helpers import log_safe
from src.repositories import source_connections_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/webhooks",
    tags=["sharepoint-webhooks"],
    dependencies=[Depends(require_sharepoint_enabled)],
)

#: Real Graph delivery payloads are small JSON documents (a handful of
#: resourceData-less change notifications per delivery) — this is a hard
#: ceiling against a hostile/misbehaving caller sending an oversized body,
#: not a working-set estimate. Enforced by STREAMING the body (never
#: buffering past the cap first) — same discipline as
#: ``app/api/upload.py::_stream_to_temp``.
_MAX_WEBHOOK_BODY_SIZE = 1 * 1024 * 1024  # 1 MiB
_READ_CHUNK_SIZE = 64 * 1024

#: A burst of Graph notifications for the same drive (a save, a rename, a
#: batch of file drops) coalesces onto ONE ``corpus-extraction`` run rather
#: than one per notification — the idempotency-keyed dedup in
#: ``JobsRepository.enqueue`` collapses every call within this window onto
#: the first job it creates, so this is "wait this long after the FIRST
#: notification in a burst before actually running", not a per-call delay.
_WEBHOOK_DEBOUNCE_SECONDS = 60

_DEFAULT_WEBHOOK_MIN_INTERVAL_SECONDS = 300
_MAX_WEBHOOK_MIN_INTERVAL_SECONDS = 86400
_MAX_ASSESSED_DRIVES = 10
_AUDIT_FIELD_MAX_CHARS = 200
_AUDIT_LIST_MAX_ITEMS = 10
_LAST_WEBHOOK_RUN_AFTER_KEY = "webhook_last_run_after"
_LAST_WEBHOOK_JOB_KEY = "webhook_last_job_id"
_CURSOR_PERSIST_LOCKS: Dict[str, anyio.Lock] = {}


def _cursor_persist_lock(connection_id: str) -> anyio.Lock:
    return _CURSOR_PERSIST_LOCKS.setdefault(connection_id, anyio.Lock())


async def _read_bounded_body(request: Request) -> bytes:
    """Stream the request body, aborting with ``413`` the moment the
    cumulative size exceeds :data:`_MAX_WEBHOOK_BODY_SIZE` — never buffers
    an oversized body in memory first."""
    total = 0
    chunks: List[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > _MAX_WEBHOOK_BODY_SIZE:
            raise HTTPException(status_code=413, detail="webhook_payload_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _sharepoint_connection(connection_id: str) -> Dict[str, Any] | None:
    row = source_connections_repo().get(connection_id)
    if row is None or row.get("source_type") != "sharepoint":
        return None
    return row


def _verified_notifications(notifications: List[Any], secret: str) -> List[Dict[str, Any]]:
    """Every element of ``value`` whose ``clientState`` matches ``secret`` in
    constant time. Checks EVERY element (never short-circuits on the first
    match) so the walk's shape does not itself leak how many notifications
    verified."""
    verified = []
    for item in notifications:
        if not isinstance(item, dict):
            continue
        client_state = item.get("clientState")
        if not isinstance(client_state, str):
            continue
        # Compare as BYTES. `hmac.compare_digest` raises TypeError on a str
        # that is not ASCII-only, and `clientState` is fully caller-supplied
        # — so comparing the str directly turns any non-ASCII value into an
        # unhandled 500. That would defeat this module's whole "never an
        # oracle" property: only a request that reaches this line has a real
        # connection WITH a secret configured, so a 500-vs-202 split would
        # answer exactly the question every other path refuses to. Encoding
        # both sides keeps the comparison constant-time and total.
        if hmac.compare_digest(client_state.encode("utf-8"), secret.encode("utf-8")):
            verified.append(item)
    return verified


@router.post("/sharepoint/{connection_id}")
async def receive_sharepoint_webhook(connection_id: str, request: Request) -> Response:
    """Graph validation handshake + change-notification delivery — see the
    module docstring for the full contract. ``200``/``202``/``413``/``499``, or ``503``
    when a notification that passed the ``clientState`` check could not be
    recorded (Graph retries it); never a status that reveals whether
    ``connection_id`` names a real SharePoint connection or a configured secret."""
    validation_token = request.query_params.get("validationToken")
    if validation_token is not None:
        # Handshake only — no body read, no connection lookup, no side
        # effects (Graph's own contract: echo verbatim within 10s).
        return PlainTextResponse(validation_token, status_code=200)

    try:
        body = await _read_bounded_body(request)
    except ClientDisconnect:
        logger.warning("sharepoint webhook: the sender closed the connection before the body was read")
        return Response(status_code=499)

    try:
        payload = json.loads(body) if body else {}
    except (json.JSONDecodeError, ValueError):
        payload = {}

    notifications = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(notifications, list):
        notifications = []

    row = await run_in_threadpool(_sharepoint_connection, connection_id)
    secret = await run_in_threadpool(webhook_secret, connection_id) if row else None

    if row is not None and notifications and secret:
        verified = _verified_notifications(notifications, secret)
        if verified:
            try:
                verified = await _route_directory(connection_id, verified)
            except Exception:
                logger.exception("sharepoint webhook: directory routing for connection %s failed", connection_id)
                return JSONResponse({"status": "retry"}, status_code=503)
            if not verified:
                return JSONResponse({"status": "accepted"}, status_code=202)
            verified = await _dispatch_managed(row, connection_id, verified)
            if not verified:
                return JSONResponse({"status": "accepted"}, status_code=202)
            return JSONResponse(
                {"status": "accepted"},
                status_code=202,
                background=BackgroundTask(_process_verified_notifications, connection_id, verified),
            )
        if notifications:
            # At least one notification arrived for a connection that DOES
            # have a secret configured, but none of them matched — a real
            # rejection worth a row, unlike the "nothing to check against"
            # paths below (unknown connection, no secret configured yet,
            # empty/malformed body), which stay silent — see module
            # docstring: never an oracle at the response layer, but the
            # audit log is admin-only and this route carries no user
            # identity, so log_safe(user_id=None, ...) is the entire audit
            # signal (mirrors app/api/jira_webhooks.py's
            # webhook.jira_rejected).
            await run_in_threadpool(
                log_safe,
                user_id=None,
                action="webhook.sharepoint_rejected",
                resource=f"source_connection:{connection_id}",
                params={"notification_count": len(notifications)},
                result="denied",
            )

    return JSONResponse({"status": "accepted"}, status_code=202)


async def _route_directory(connection_id: str, verified: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    handled, rest, outcome = await run_in_threadpool(route_directory, connection_id, verified)
    if not handled:
        return rest
    await run_in_threadpool(
        log_safe,
        user_id=None,
        action="webhook.sharepoint_received",
        resource=f"source_connection:{connection_id}",
        params={
            "notification_count": len(handled),
            "subscription_ids": _bounded_strings(handled, "subscriptionId"),
            "resources": _bounded_strings(handled, "resource"),
            "change_types": _bounded_strings(handled, "changeType"),
            "decision": "directory",
            **outcome,
        },
    )
    return rest


async def _dispatch_managed(
    row: Dict[str, Any], connection_id: str, verified: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    drive_of = [change_scope.notification_drive_id(row, n) for n in verified]
    drive_ids = [d for d in dict.fromkeys(drive_of) if d is not None]
    managed, _legacy = await run_in_threadpool(partition_by_management, connection_id, drive_ids)
    if not managed:
        return verified
    try:
        dispatched = await run_in_threadpool(dispatch_generation, connection_id, managed)
    except Exception:
        logger.exception("sharepoint webhook: generation dispatch for connection %s failed", connection_id)
        return verified
    handled = [n for n, d in zip(verified, drive_of) if d in managed]
    await run_in_threadpool(
        log_safe,
        user_id=None,
        action="webhook.sharepoint_received",
        resource=f"source_connection:{connection_id}",
        params={
            "notification_count": len(handled),
            "subscription_ids": _bounded_strings(handled, "subscriptionId"),
            "resources": _bounded_strings(handled, "resource"),
            "change_types": _bounded_strings(handled, "changeType"),
            "decision": "generation",
            "drive_ids": [d[:_AUDIT_FIELD_MAX_CHARS] for d in managed[:_AUDIT_LIST_MAX_ITEMS]],
            "requested_gens": [d["requested_gen"] for d in dispatched["drives"]][:_AUDIT_LIST_MAX_ITEMS],
        },
    )
    return [n for n, d in zip(verified, drive_of) if d not in managed]


def _bounded_strings(notifications: List[Dict[str, Any]], field: str) -> List[str]:
    values: List[str] = []
    for notification in notifications:
        value = notification.get(field)
        if isinstance(value, str) and value:
            bounded = value[:_AUDIT_FIELD_MAX_CHARS]
            if bounded not in values:
                values.append(bounded)
    return values[:_AUDIT_LIST_MAX_ITEMS]


def _webhook_min_interval_seconds() -> int:
    from app.instance_config import get_value

    raw = get_value("extraction", "webhook_min_interval_s", default=_DEFAULT_WEBHOOK_MIN_INTERVAL_SECONDS)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_WEBHOOK_MIN_INTERVAL_SECONDS
    return max(0, min(value, _MAX_WEBHOOK_MIN_INTERVAL_SECONDS))


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _previous_job_activity(job_id: Any) -> datetime | None:
    from src.repositories import jobs_repo

    if not isinstance(job_id, str):
        return None
    job = jobs_repo().get(job_id)
    if not job:
        return None
    return _parse_iso(job.get("finished_at") or job.get("started_at"))


def _previous_run_finished(connection_id: Any) -> datetime | None:
    from src.repositories import RequiresPostgresBackend, extraction_runs_repo

    if not isinstance(connection_id, str):
        return None
    try:
        run = extraction_runs_repo().last_finished(connection_id)
    except RequiresPostgresBackend:
        return None
    return _parse_iso(run.get("finished_at")) if run else None


def _earliest_run_after(row: Dict[str, Any], now: datetime) -> datetime:
    earliest = now + timedelta(seconds=_WEBHOOK_DEBOUNCE_SECONDS)
    interval = _webhook_min_interval_seconds()
    extraction = (row.get("config") or {}).get("extraction") or {}
    last = _parse_iso(extraction.get(_LAST_WEBHOOK_RUN_AFTER_KEY))
    for activity in (
        _previous_job_activity(extraction.get(_LAST_WEBHOOK_JOB_KEY)),
        _previous_run_finished(row.get("id")),
    ):
        if activity is not None and (last is None or activity > last):
            last = activity
    if interval and last is not None:
        earliest = max(earliest, last + timedelta(seconds=interval))
    return earliest


async def _assess_notifications(
    row: Dict[str, Any], verified: List[Dict[str, Any]]
) -> List[change_scope.DriveAssessment]:
    drive_ids: List[str] = []
    assessments: List[change_scope.DriveAssessment] = []
    for notification in verified:
        drive_id = change_scope.notification_drive_id(row, notification)
        if drive_id is None:
            assessments.append(change_scope.DriveAssessment(None, change_scope.UNKNOWN, "drive_unresolved"))
        elif drive_id not in drive_ids:
            drive_ids.append(drive_id)
    if len(drive_ids) > _MAX_ASSESSED_DRIVES:
        assessments.append(change_scope.DriveAssessment(None, change_scope.UNKNOWN, "too_many_drives"))
        return assessments
    for drive_id in drive_ids:
        assessments.append(await change_scope.assess_drive(row, drive_id))
    return assessments


def _persist_cursors(
    connection_id: str, assessments: List[change_scope.DriveAssessment], *, hold_unsettled: bool = False
) -> None:
    updates = {
        a.drive_id: a.cursor
        for a in assessments
        if a.drive_id and a.cursor and not (hold_unsettled and a.verdict != change_scope.OUT_OF_SCOPE)
    }
    if not updates:
        return
    row = _sharepoint_connection(connection_id)
    if row is None:
        return
    cursors = change_scope.stored_cursors(row)
    cursors.update(updates)
    source_connections_repo().merge_extraction(connection_id, {change_scope.CURSORS_KEY: cursors})


async def _process_verified_notifications(connection_id: str, verified: List[Dict[str, Any]]) -> None:
    try:
        await _handle_verified_notifications(connection_id, verified)
    except Exception:
        logger.exception("sharepoint webhook: handling verified notifications for connection %s failed", connection_id)


async def _handle_verified_notifications(connection_id: str, verified: List[Dict[str, Any]]) -> None:
    from app.api.admin_sharepoint import _extraction_readiness

    row = await run_in_threadpool(_sharepoint_connection, connection_id)
    if row is None:
        return
    usable, _reason = await run_in_threadpool(_extraction_readiness)
    if not usable:
        return

    managed = await run_in_threadpool(content_managed_drives, connection_id)
    if managed:
        drive_of = [change_scope.notification_drive_id(row, n) for n in verified]
        unmanaged = [(n, d) for n, d in zip(verified, drive_of) if d is not None and d not in managed]
        if unmanaged:
            await _record_unmanaged_drives(connection_id, unmanaged)
        verified = [n for n, d in zip(verified, drive_of) if d is None or d in managed]
        if not verified:
            return

    assessments = await _assess_notifications(row, verified)
    decision = change_scope.combine(assessments)
    params: Dict[str, Any] = {
        "notification_count": len(verified),
        "subscription_ids": _bounded_strings(verified, "subscriptionId"),
        "resources": _bounded_strings(verified, "resource"),
        "change_types": _bounded_strings(verified, "changeType"),
        "decision": decision,
        "reasons": sorted({a.reason for a in assessments}),
        "job_id": None,
    }
    dispatched: Dict[str, Any] = {}
    if decision != change_scope.OUT_OF_SCOPE:
        dispatched = await run_in_threadpool(_dispatch_extraction, connection_id)
    cursor_held = bool(dispatched.pop("running", False))
    params.update(dispatched)
    params["cursor_held"] = cursor_held
    await run_in_threadpool(
        log_safe,
        user_id=None,
        action="webhook.sharepoint_received",
        resource=f"source_connection:{connection_id}",
        params=params,
    )
    async with _cursor_persist_lock(connection_id):
        await run_in_threadpool(_persist_cursors, connection_id, assessments, hold_unsettled=cursor_held)
    logger.info(
        "sharepoint webhook: connection %s decision=%s job=%s",
        connection_id,
        decision,
        params["job_id"],
    )


async def _record_unmanaged_drives(connection_id: str, unmanaged: List[tuple[Dict[str, Any], str]]) -> None:
    notifications = [n for n, _drive in unmanaged]
    drive_ids = list(dict.fromkeys(drive for _n, drive in unmanaged))
    await run_in_threadpool(
        log_safe,
        user_id=None,
        action="webhook.sharepoint_received",
        resource=f"source_connection:{connection_id}",
        params={
            "notification_count": len(notifications),
            "subscription_ids": _bounded_strings(notifications, "subscriptionId"),
            "resources": _bounded_strings(notifications, "resource"),
            "change_types": _bounded_strings(notifications, "changeType"),
            "decision": "unmanaged_drive",
            "drive_ids": [d[:_AUDIT_FIELD_MAX_CHARS] for d in drive_ids[:_AUDIT_LIST_MAX_ITEMS]],
        },
    )
    logger.info(
        "sharepoint webhook: connection %s notification for %d drive(s) without a first load, no crawl queued",
        connection_id,
        len(drive_ids),
    )


def _shard_crawl_still_live(connection_id: str) -> bool:
    from connectors.sharepoint.crawler import _shard_children_still_live

    try:
        return _shard_children_still_live(connection_id)
    except Exception:  # noqa: BLE001
        return True


def _dispatch_extraction(connection_id: str) -> Dict[str, Any]:
    from app.api.admin_sharepoint import _extraction_idempotency_key, _extraction_run_already_in_flight
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    in_flight_run = _extraction_run_already_in_flight(connection_id)
    if in_flight_run is not None and _shard_crawl_still_live(connection_id):
        return {"job_id": None, "run_id": in_flight_run, "deduped": True, "running": True}
    row = _sharepoint_connection(connection_id) or {}
    run_after = _earliest_run_after(row, datetime.now(timezone.utc))
    job = jobs_repo().enqueue(
        "corpus-extraction",
        {"connection_id": connection_id},
        idempotency_key=_extraction_idempotency_key(connection_id),
        run_after=run_after,
        max_attempts=job_max_attempts("corpus-extraction"),
    )
    if not job["deduped"]:
        source_connections_repo().merge_extraction(
            connection_id,
            {_LAST_WEBHOOK_RUN_AFTER_KEY: run_after.isoformat(), _LAST_WEBHOOK_JOB_KEY: job["id"]},
        )
    return {
        "job_id": job["id"],
        "deduped": job["deduped"],
        "run_after": run_after.isoformat(),
        "running": bool(job["deduped"]) and job.get("status") == "running",
    }
