from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from src.inbox_roll_up import asks_person
from src.push.config import (
    ENVIRONMENTS,
    apns_config,
    apns_enabled,
    credentials_ready,
    inbox_burst_limit,
    inbox_max_age_minutes,
)
from src.push.inbox_signal import CLOSED, PENDING, enqueue_drain
from src.push.service import (
    INBOX_JOB_PRIORITY,
    INBOX_TTL_S,
    INBOX_UPDATE_TTL_S,
    KIND_INBOX,
    KIND_INBOX_SUMMARY,
    KIND_RETRACT,
    queue_job,
    reconcile_stranded,
)
from src.push.statuses import ALERT_NEEDS_YOU, QUEUED, SENT, SUPPRESSED_BURST

logger = logging.getLogger(__name__)

DRAIN_BATCH = 100
MAX_DRAIN_BATCHES = 10
CLOSURE_BATCH = 200
SUMMARY_BATCH = 200
OFF_BATCH = 1000


def inbox_event_key(notification_id: str, generation: int) -> str:
    return f"inbox:{notification_id}:{generation}"


def retract_event_key(notification_id: str, generation: int) -> str:
    return f"{KIND_RETRACT}:{inbox_event_key(notification_id, generation)}"


def run_inbox_drain(payload: dict) -> dict:
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo, push_deliveries_repo

    try:
        inbox = notifications_inbox_repo()
        push_deliveries_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    if not apns_enabled():
        return {"status": "off", "suppressed": inbox.suppress_pending_push(limit=OFF_BATCH)}
    only = payload.get("only")
    result = {"status": "ok", "claimed": 0, "queued": 0, "retracted": 0}
    if only != CLOSED:
        result["claimed"], result["queued"] = _drain_pending()
    if only != PENDING:
        result["retracted"] = _drain_closures()
    if only is None:
        result["summaries"] = _arm_summaries()
        reconcile_stranded()
    return result


def _drain_pending() -> tuple[int, int]:
    config = apns_config()
    ready = {env for env in ENVIRONMENTS if credentials_ready(config, env)}
    claimed = queued = 0
    for _ in range(MAX_DRAIN_BATCHES):
        taken, armed = _drain_batch(ready)
        claimed += taken
        queued += _queue(armed)
        if taken < DRAIN_BATCH:
            return claimed, queued
    enqueue_drain(PENDING)
    return claimed, queued


def _queue(armed: list[dict[str, Any]]) -> int:
    if not armed:
        return 0
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    now = datetime.now(UTC)
    for delivery in armed:
        queue_job(
            jobs,
            delivery["id"],
            delivery["arm_generation"],
            now,
            priority=INBOX_JOB_PRIORITY,
        )
    return len(armed)


def expiry(now: datetime, needs_you: bool, deadline: datetime | None) -> datetime:
    own = now + timedelta(seconds=INBOX_TTL_S if needs_you else INBOX_UPDATE_TTL_S)
    return own if deadline is None else min(own, deadline)


def _drain_batch(ready: set[str]) -> tuple[int, list[dict[str, Any]]]:
    from app.notifications import NEEDS_YOU_KINDS
    from src.repositories import notifications_inbox_repo, push_deliveries_repo, push_devices_repo

    inbox = notifications_inbox_repo()
    deliveries = push_deliveries_repo()
    devices = push_devices_repo()
    max_age, limit = inbox_max_age_minutes(), inbox_burst_limit()
    armed: list[dict[str, Any]] = []
    with inbox.engine.begin() as conn:
        rows = inbox.claim_pending_push_on(conn, limit=DRAIN_BATCH, max_age_minutes=max_age)
        if not rows:
            return 0, []
        due = [row for row in rows if row["due"]] if ready else []
        due.sort(key=lambda row: not asks_person(row, NEEDS_YOU_KINDS))
        by_user: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if due:
            for device in devices.inbox_targets_on(conn, sorted({str(row["user_id"]) for row in due})):
                if device["environment"] in ready:
                    by_user[str(device["user_id"])].append(device)
        phones = [device for owned in by_user.values() for device in owned]
        counts = deliveries.recent_inbox_counts_on(conn, [device["id"] for device in phones])
        now = datetime.now(UTC)
        for row in due:
            asks = asks_person(row, NEEDS_YOU_KINDS)
            for device in by_user[str(row["user_id"])]:
                if device["alert_level"] == ALERT_NEEDS_YOU and not asks:
                    continue
                over = counts.get(device["id"], 0) >= limit
                delivery = deliveries.enqueue_on(
                    conn,
                    event_key=inbox_event_key(row["id"], row["push_generation"]),
                    kind=KIND_INBOX,
                    user_id=row["user_id"],
                    device_id=device["id"],
                    binding_generation=device["binding_generation"],
                    session_id=None,
                    target_id=None,
                    expires_at=expiry(now, asks, row["expires_at"]),
                    notification_id=row["id"],
                    generation=row["push_generation"],
                    status=SUPPRESSED_BURST if over else QUEUED,
                )
                if delivery is not None and not over:
                    counts[device["id"]] = counts.get(device["id"], 0) + 1
                    armed.append(delivery)
        inbox.mark_push_done_on(conn, [row["id"] for row in rows])
    return len(rows), armed


def _arm_summaries() -> int:
    from app.notifications import NEEDS_YOU_KINDS
    from src.repositories import push_deliveries_repo

    deliveries = push_deliveries_repo()
    armed: list[dict[str, Any]] = []
    expires_at = datetime.now(UTC) + timedelta(seconds=INBOX_UPDATE_TTL_S)
    for row in deliveries.summary_due(limit=SUMMARY_BATCH, needs_you_kinds=sorted(NEEDS_YOU_KINDS)):
        delivery = deliveries.enqueue(
            event_key=f"{KIND_INBOX_SUMMARY}:{row['device_id']}:{uuid.uuid4()}",
            kind=KIND_INBOX_SUMMARY,
            user_id=row["user_id"],
            device_id=row["device_id"],
            binding_generation=row["binding_generation"],
            session_id=None,
            target_id=None,
            expires_at=expires_at,
        )
        if delivery is not None:
            armed.append(delivery)
    return _queue(armed)


def _drain_closures() -> int:
    from src.repositories import push_deliveries_repo

    deliveries = push_deliveries_repo()
    armed: list[dict[str, Any]] = []
    with deliveries.engine.begin() as conn:
        closures = deliveries.claim_closures_on(conn, limit=CLOSURE_BATCH)
        if not closures:
            return 0
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        later: set[int] = set()
        for row in deliveries.deliveries_of_closures_on(conn, closures):
            if row["status"] == SENT:
                latest[(row["notification_id"], row["device_id"])] = row
            else:
                later.add(int(row["closure_id"]))
        expires_at = datetime.now(UTC) + timedelta(seconds=INBOX_TTL_S)
        for key in sorted(latest):
            row = latest[key]
            delivery = deliveries.enqueue_on(
                conn,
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
        deliveries.settle_closures_on(conn, done=[c for c in closures if c not in later], later=sorted(later))
    return _queue(armed)
