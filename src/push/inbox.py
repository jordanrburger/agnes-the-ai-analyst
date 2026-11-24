from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from src.push.config import ENVIRONMENTS, apns_config, credentials_ready, inbox_max_age_minutes
from src.push.inbox_signal import enqueue_drain
from src.push.service import INBOX_TTL_S, KIND_INBOX, KIND_RETRACT, queue_job, reconcile_stranded
from src.push.statuses import ALERT_NEEDS_YOU

logger = logging.getLogger(__name__)

DRAIN_BATCH = 100
MAX_DRAIN_BATCHES = 10
RETRACT_BATCH = 200
RETRACT_WITHIN = timedelta(days=7)


def inbox_event_key(notification_id: str, generation: int) -> str:
    return f"inbox:{notification_id}:{generation}"


def retract_event_key(notification_id: str, generation: int) -> str:
    return f"{KIND_RETRACT}:{inbox_event_key(notification_id, generation)}"


def run_inbox_drain(payload: dict) -> dict:
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo, push_deliveries_repo

    try:
        notifications_inbox_repo()
        push_deliveries_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    config = apns_config()
    ready = {env for env in ENVIRONMENTS if credentials_ready(config, env)}
    claimed = queued = 0
    more = True
    for _ in range(MAX_DRAIN_BATCHES):
        taken, armed = _drain_batch(ready)
        claimed += taken
        queued += _queue(armed)
        if taken < DRAIN_BATCH:
            more = False
            break
    if more:
        enqueue_drain()
    retracted = _retract() if config.enabled else 0
    if config.enabled:
        reconcile_stranded()
    return {"status": "ok", "claimed": claimed, "queued": queued, "retracted": retracted}


def _queue(armed: list[dict[str, Any]]) -> int:
    if not armed:
        return 0
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    now = datetime.now(UTC)
    for delivery in armed:
        queue_job(jobs, delivery["id"], delivery["arm_generation"], now)
    return len(armed)


def _drain_batch(ready: set[str]) -> tuple[int, list[dict[str, Any]]]:
    from app.notifications import NEEDS_YOU_KINDS
    from src.repositories import notifications_inbox_repo, push_deliveries_repo, push_devices_repo

    inbox = notifications_inbox_repo()
    deliveries = push_deliveries_repo()
    devices = push_devices_repo()
    max_age = inbox_max_age_minutes()
    armed: list[dict[str, Any]] = []
    with inbox.engine.begin() as conn:
        rows = inbox.claim_pending_push_on(conn, limit=DRAIN_BATCH, max_age_minutes=max_age)
        if not rows:
            return 0, []
        due = [row for row in rows if row["due"]] if ready else []
        by_user: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if due:
            for device in devices.inbox_targets_on(conn, sorted({str(row["user_id"]) for row in due})):
                if device["environment"] in ready:
                    by_user[str(device["user_id"])].append(device)
        expires_at = datetime.now(UTC) + timedelta(seconds=INBOX_TTL_S)
        for row in due:
            own_expiry = row["expires_at"]
            for device in by_user[str(row["user_id"])]:
                if device["alert_level"] == ALERT_NEEDS_YOU and row["kind"] not in NEEDS_YOU_KINDS:
                    continue
                delivery = deliveries.enqueue_on(
                    conn,
                    event_key=inbox_event_key(row["id"], row["push_generation"]),
                    kind=KIND_INBOX,
                    user_id=row["user_id"],
                    device_id=device["id"],
                    binding_generation=device["binding_generation"],
                    session_id=None,
                    target_id=None,
                    expires_at=expires_at if own_expiry is None else min(expires_at, own_expiry),
                    notification_id=row["id"],
                    generation=row["push_generation"],
                )
                if delivery is not None:
                    armed.append(delivery)
        inbox.mark_push_done_on(conn, [row["id"] for row in rows])
    return len(rows), armed


def _retract() -> int:
    from src.repositories import push_deliveries_repo

    deliveries = push_deliveries_repo()
    armed: list[dict[str, Any]] = []
    expires_at = datetime.now(UTC) + timedelta(seconds=INBOX_TTL_S)
    for row in deliveries.inbox_to_retract(limit=RETRACT_BATCH, sent_within=RETRACT_WITHIN):
        delivery = deliveries.enqueue(
            event_key=retract_event_key(row["notification_id"], row["generation"]),
            kind=KIND_RETRACT,
            user_id=row["user_id"],
            device_id=row["device_id"],
            binding_generation=row["binding_generation"],
            session_id=None,
            target_id=None,
            expires_at=expires_at,
            notification_id=row["notification_id"],
            generation=row["generation"],
        )
        if delivery is not None:
            armed.append(delivery)
    return _queue(armed)
