from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.personal_agent.audience import personal_agent_eligible
from src.personal_agent.owner_reads import deps_readable_by
from src.personal_agent.settings import (
    feature_enabled,
    instance_digest_time,
    instance_timezone,
    valid_digest_time,
    valid_timezone,
)

log = logging.getLogger(__name__)

DIGEST_JOB_KIND = "personal-agent-digest"
PERSONAL = "personal"
INSTANCE_DEFAULT = "instance_default"
PAGE_PATH = "/me/artifact-updates"
THREAD_KINDS = frozenset({"comment", "mention"})
SKIPPED_DISPOSITIONS = ("unimportant",)
UNAVAILABLE_DISPOSITIONS = ("inaccessible",)
DIGEST_LOOKBACK_DAYS = 2
LIST_LIMIT = 7


def digest_enabled() -> bool:
    from app.switches import switch_value

    return feature_enabled() and bool(switch_value("personal_agent_digest"))


def instance_schedule() -> tuple[str, str]:
    return instance_digest_time(), instance_timezone()


def effective_schedule(row: dict[str, Any], instance: tuple[str, str] | None = None) -> dict[str, str]:
    default_time, default_zone = instance or instance_schedule()
    own_time = row.get("digest_local_time")
    own_zone = row.get("timezone")
    time_is_own = valid_digest_time(own_time)
    zone_is_own = valid_timezone(own_zone)
    return {
        "digest_local_time": str(own_time) if time_is_own else default_time,
        "digest_local_time_source": PERSONAL if time_is_own else INSTANCE_DEFAULT,
        "timezone": str(own_zone).strip() if zone_is_own else default_zone,
        "timezone_source": PERSONAL if zone_is_own else INSTANCE_DEFAULT,
    }


def _wall_time(text: str) -> time:
    hour, minute = text.split(":")
    return time(int(hour), int(minute))


def _is_due(schedule: dict[str, str], now: datetime) -> tuple[bool, date]:
    local = now.astimezone(ZoneInfo(schedule["timezone"]))
    return local.replace(tzinfo=None).time() >= _wall_time(schedule["digest_local_time"]), local.date()


def due_users(now: datetime) -> list[tuple[str, date, str]]:
    from src.repositories import personal_agent_digests_repo

    if not digest_enabled():
        return []
    repo = personal_agent_digests_repo()
    done = repo.digested_since(now.astimezone(UTC).date() - timedelta(days=DIGEST_LOOKBACK_DAYS))
    instance = instance_schedule()
    due: list[tuple[str, date, str]] = []
    for row in repo.schedule_inputs():
        schedule = effective_schedule(row, instance)
        user_id = str(row["user_id"])
        reached, local_date = _is_due(schedule, now)
        if reached and (user_id, local_date) not in done:
            due.append((user_id, local_date, schedule["timezone"]))
    return due


def digest_text(items: int, counts: dict[str, int]) -> str:
    skipped = sum(counts.get(name, 0) for name in SKIPPED_DISPOSITIONS + UNAVAILABLE_DISPOSITIONS)
    parts = []
    if items:
        parts.append(f"{items} parked for you")
    if skipped:
        parts.append(f"{skipped} judged not worth a message")
    return "Your artifact digest: " + ", ".join(parts) + "."


def claim_digest(
    user_id: str, local_date: date, timezone: str, claim: str, now: datetime | None = None
) -> dict[str, Any]:
    from src.repositories import personal_agent_digests_repo

    digest_id = f"pdg_{uuid4().hex}"
    return personal_agent_digests_repo().claim(
        digest_id=digest_id,
        user_id=user_id,
        local_date=local_date,
        timezone=timezone,
        cutoff_at=now or datetime.now(UTC),
        claim_token=claim,
        outbox_id=f"pao_{uuid4().hex}",
        url=f"{PAGE_PATH}?digest={digest_id}",
        make_text=digest_text,
    )


def enqueue_due(now: datetime | None = None) -> int:
    from src.repositories import jobs_repo

    moment = now or datetime.now(UTC)
    queued = 0
    for user_id, local_date, zone in due_users(moment):
        if not personal_agent_eligible(user_id):
            continue
        job = jobs_repo().enqueue(
            DIGEST_JOB_KIND,
            {"user_id": user_id, "local_date": local_date.isoformat(), "timezone": zone},
            idempotency_key=f"{DIGEST_JOB_KIND}:{user_id}:{local_date.isoformat()}",
        )
        queued += 1 if job else 0
    return queued


def run_digest_job(payload: dict, claim: Any, now: datetime | None = None) -> dict[str, Any]:
    from src.personal_agent.batches import live_reason
    from src.personal_agent.delivery import enqueue_outbox
    from src.repositories import personal_agent_digests_repo, personal_agent_settings_repo

    user_id = str(payload.get("user_id") or "")
    if not digest_enabled() or live_reason(user_id) is not None:
        return {"skipped": "not_active"}
    try:
        local_date = date.fromisoformat(str(payload.get("local_date")))
    except ValueError:
        return {"skipped": "bad_date"}
    schedule = effective_schedule(personal_agent_settings_repo().get(user_id))
    reached, today = _is_due(schedule, now or datetime.now(UTC))
    if today != local_date:
        return {"skipped": "stale_date"}
    if not reached:
        return {"skipped": "not_due"}
    result = claim_digest(user_id, local_date, schedule["timezone"], claim.lease_token)
    digest = result["digest"]
    if digest["state"] in ("ready", "composing"):
        outbox = personal_agent_digests_repo().outbox_for_digest(digest["id"])
        if outbox is not None:
            enqueue_outbox(str(outbox["id"]))
    return {"digest": digest["id"], "state": digest["state"], "created": result["created"]}


def _artifact_view(cache: dict[str, dict | None], artifact_id: str) -> dict | None:
    from src.repositories import artifacts_repo

    if artifact_id not in cache:
        cache[artifact_id] = artifacts_repo().get(artifact_id)
    return cache[artifact_id]


def _titled(cache: dict[str, dict | None], artifact_id: str) -> dict[str, Any]:
    from src.artifacts.feed import artifact_url

    artifact = _artifact_view(cache, artifact_id)
    if artifact is None:
        return {"artifact_id": artifact_id, "artifact_title": None, "artifact_url": None}
    return {
        "artifact_id": artifact_id,
        "artifact_title": artifact.get("title"),
        "artifact_url": artifact_url(artifact),
    }


def _event_dep(row: dict[str, Any]) -> dict[str, Any] | None:
    artifact_id = row.get("artifact_id")
    if not artifact_id:
        return None
    thread_ids = [str(row["thread_id"])] if row.get("kind") in THREAD_KINDS and row.get("thread_id") else []
    reply_ids = [str(row["comment_id"])] if thread_ids and row.get("comment_id") else []
    return {
        "artifact_id": str(artifact_id),
        "thread_ids": thread_ids,
        "reply_ids": [rid for rid in reply_ids if rid not in thread_ids],
    }


def render(digest_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
    from src.repositories import personal_agent_digests_repo

    repo = personal_agent_digests_repo()
    digest = repo.get(digest_id)
    if digest is None or str(digest["user_id"]) != str(user["id"]) or digest["state"] not in ("ready", "delivered"):
        return None
    judged = {**user, "is_admin": False}
    cache: dict[str, dict | None] = {}
    unavailable = 0
    items = []
    for item in repo.items(digest_id):
        if not deps_readable_by(judged, item["deps"]):
            unavailable += 1
            continue
        items.append(
            {
                "id": item["id"],
                "event_id": item["event_id"],
                "summary": item["summary"],
                "created_at": item["created_at"],
                **_titled(cache, str(item["artifact_id"])),
            }
        )
    skipped_rows = repo.dispositions(digest_id, SKIPPED_DISPOSITIONS)
    reported = repo.reported_event_ids(str(user["id"]), [str(row["event_id"]) for row in skipped_rows])
    skipped = []
    for row in skipped_rows:
        artifact_id = row.get("artifact_id")
        dep = _event_dep(row)
        if dep is None or not deps_readable_by(judged, [dep]):
            unavailable += 1
            continue
        skipped.append(
            {
                "event_id": row["event_id"],
                "kind": row["kind"],
                "created_at": row["event_created_at"],
                "reported": str(row["event_id"]) in reported,
                **_titled(cache, str(artifact_id)),
            }
        )
    unavailable += len(repo.dispositions(digest_id, UNAVAILABLE_DISPOSITIONS))
    return {
        "id": digest["id"],
        "local_date": digest["local_date"],
        "timezone": digest["timezone"],
        "state": digest["state"],
        "created_at": digest["created_at"],
        "delivered_at": digest["delivered_at"],
        "items": items,
        "skipped": skipped,
        "unavailable_count": unavailable,
    }


def conversation_message(digest_id: str, user_id: str) -> str | None:
    from src.personal_agent.messages import digest_message
    from src.repositories import personal_agent_digests_repo, users_repo

    person = users_repo().get_by_id(user_id)
    view = render(digest_id, person) if person is not None else None
    if view is None:
        return None
    event_ids = [str(item["event_id"]) for item in view["items"] if item.get("event_id")]
    return digest_message(view, personal_agent_digests_repo().event_kinds(event_ids))


def render_recent(user: dict[str, Any], limit: int = LIST_LIMIT) -> list[dict[str, Any]]:
    from src.repositories import personal_agent_digests_repo

    rendered = []
    for digest in personal_agent_digests_repo().recent(str(user["id"]), limit):
        view = render(str(digest["id"]), user)
        if view is not None:
            rendered.append(view)
    return rendered


def report_missed(user_id: str, event_id: str) -> dict[str, Any] | None:
    from src.repositories import personal_agent_digests_repo, users_repo

    repo = personal_agent_digests_repo()
    event = repo.disposed_event(user_id, event_id)
    person = users_repo().get_by_id(user_id)
    dep = _event_dep(event) if event else None
    if person is None or dep is None or not deps_readable_by({**person, "is_admin": False}, [dep]):
        return None
    return repo.report_missed(user_id, event_id)
