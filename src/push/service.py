from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.push import presence
from src.push.config import apns_config, apns_enabled, credentials_ready
from src.push.statuses import RECONCILE_AFTER_S

logger = logging.getLogger(__name__)

KIND_ANSWER = "answer"
KIND_APPROVAL = "approval"
KIND_QUESTION = "question"
KIND_HAND = "hand"
KIND_RETRACT = "retract"
KIND_INBOX = "inbox"
KIND_INBOX_SUMMARY = "inbox_summary"
KINDS = (KIND_ANSWER, KIND_APPROVAL, KIND_QUESTION, KIND_HAND)
CARD_KINDS = (KIND_APPROVAL, KIND_QUESTION)

PUSH_JOB_KIND = "push-deliver"
GRACE_S = 5
COALESCE_S = 30
SERVER_RETRY_S = 15 * 60
RATE_LIMIT_RETRY_S = 120
MAX_ATTEMPTS = 5
ANSWER_TTL_S = 60 * 60
CARD_TTL_FALLBACK_S = 30 * 60
RETRACT_TTL_S = 60 * 60
INBOX_TTL_S = 24 * 60 * 60
INBOX_UPDATE_TTL_S = 4 * 60 * 60
INBOX_JOB_PRIORITY = -10
SURFACES = frozenset({"web"})


@dataclass(frozen=True)
class PushIntent:
    kind: str
    session_id: str
    target_id: str
    timeout_seconds: int | None = None
    decide: bool = False
    summary: str | None = None

    def event_key(self) -> str:
        prefix = "answer" if self.kind == KIND_ANSWER else "card"
        return f"{prefix}:{self.target_id}"

    def expires_at(self, now: datetime) -> datetime:
        if self.kind == KIND_ANSWER:
            return now + timedelta(seconds=ANSWER_TTL_S)
        return now + timedelta(seconds=self.timeout_seconds or CARD_TTL_FALLBACK_S)


def eligible_surface(surface: str | None) -> bool:
    return (surface or "") in SURFACES


def resolve_recipient(email: str | None) -> dict | None:
    if not email:
        return None
    from src.repositories import users_repo
    from src.service_accounts import is_person
    from src.user_identity import normalize_email

    user = users_repo().get_by_email_ci(normalize_email(email))
    if not user or not bool(user.get("active", True)) or not is_person(user):
        return None
    return user


def job_key(delivery_id: str, arm_generation: int) -> str:
    return f"{PUSH_JOB_KIND}:{delivery_id}:{arm_generation}"


def job_priority(kind: str, notification_id: str | None) -> int:
    return INBOX_JOB_PRIORITY if notification_id is not None or kind == KIND_INBOX_SUMMARY else 0


def queue_job(jobs: Any, delivery_id: str, arm_generation: int, run_after: datetime, *, priority: int = 0) -> None:
    jobs.enqueue(
        PUSH_JOB_KIND,
        {"delivery_id": delivery_id, "arm_generation": arm_generation},
        run_after=run_after,
        priority=priority,
        idempotency_key=job_key(delivery_id, arm_generation),
    )


def enqueue(user_id: str, intent: PushIntent) -> int:
    from src.brain_testing.holdback import hold, holding

    if holding():
        hold("push", name=intent.kind, recipient=user_id, target_id=intent.target_id)
        return 0
    if intent.kind not in KINDS or not apns_enabled():
        return 0
    from src.repositories import RequiresPostgresBackend, jobs_repo, push_deliveries_repo, push_devices_repo

    config = apns_config()
    try:
        devices = push_devices_repo().active_for_user(user_id)
        ready = [d for d in devices if credentials_ready(config, d["environment"])]
        if not ready:
            return 0
        now = datetime.now(UTC)
        expires_at = intent.expires_at(now)
        if intent.kind in CARD_KINDS and not presence.mark_card_pending(
            intent.session_id, intent.target_id, int((expires_at - now).total_seconds())
        ):
            return 0
        deliveries = push_deliveries_repo()
        jobs = jobs_repo()
        queued = 0
        for device in ready:
            armed = deliveries.enqueue(
                event_key=intent.event_key(),
                kind=intent.kind,
                user_id=user_id,
                device_id=device["id"],
                binding_generation=device["binding_generation"],
                session_id=intent.session_id,
                target_id=intent.target_id,
                expires_at=expires_at,
                decide=intent.kind == KIND_APPROVAL and intent.decide,
                card_summary=intent.summary if intent.kind == KIND_APPROVAL else None,
            )
            if armed is None:
                continue
            queue_job(jobs, armed["id"], armed["arm_generation"], now + timedelta(seconds=GRACE_S))
            queued += 1
        reconcile_stranded()
        return queued
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("push enqueue failed for session %s (%s)", intent.session_id, intent.kind, exc_info=True)
        return 0


def reconcile_stranded(limit: int = 200) -> int:
    from src.repositories import RequiresPostgresBackend, jobs_repo, push_deliveries_repo

    try:
        stranded = push_deliveries_repo().list_stranded(limit=limit, queued_after_s=RECONCILE_AFTER_S)
        if not stranded:
            return 0
        jobs = jobs_repo()
        now = datetime.now(UTC)
        for row in stranded:
            priority = job_priority(row["kind"], row["notification_id"])
            queue_job(jobs, row["id"], row["arm_generation"], now, priority=priority)
        return len(stranded)
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("push reconciliation failed", exc_info=True)
        return 0


def enqueue_for_email(email: str | None, intent: PushIntent) -> int:
    if intent.kind not in KINDS or not apns_enabled():
        return 0
    try:
        user = resolve_recipient(email)
    except Exception:
        logger.warning("push recipient lookup failed for session %s", intent.session_id, exc_info=True)
        return 0
    if user is None:
        return 0
    return enqueue(str(user["id"]), intent)


def card_resolved(session_id: str, request_id: str) -> int:
    if not apns_enabled():
        return 0
    presence.resolve_card(session_id, request_id)
    return enqueue_retract(session_id, request_id)


def enqueue_retract(session_id: str, request_id: str) -> int:
    if not apns_enabled():
        return 0
    from src.repositories import RequiresPostgresBackend, jobs_repo, push_deliveries_repo

    try:
        deliveries = push_deliveries_repo()
        sent = deliveries.sent_cards(session_id, request_id)
        if not sent:
            return 0
        jobs = jobs_repo()
        now = datetime.now(UTC)
        queued = 0
        for row in sent:
            armed = deliveries.enqueue(
                event_key=f"{KIND_RETRACT}:{request_id}",
                kind=KIND_RETRACT,
                user_id=row["user_id"],
                device_id=row["device_id"],
                binding_generation=row["binding_generation"],
                session_id=session_id,
                target_id=request_id,
                expires_at=now + timedelta(seconds=RETRACT_TTL_S),
            )
            if armed is None:
                continue
            queue_job(jobs, armed["id"], armed["arm_generation"], now)
            queued += 1
        return queued
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("push retract enqueue failed for session %s", session_id, exc_info=True)
        return 0
