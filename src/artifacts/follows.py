from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.artifacts.identity import human_actor, is_agent_credential

DEFAULT_MAX_PER_USER = 500
DEFAULT_OPEN_EXPIRY_DAYS = 14
DEFAULT_BACKFILL_DAYS = 30
DEFAULT_EVENTS_RETENTION_DAYS = 90
DEFAULT_FEED_SCAN_LIMIT = 1000


def feature_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("personal_artifact_agent"))


def _setting(key: str, default: int) -> int:
    from app.instance_config import get_value

    value = get_value("artifacts", "follows", key, default=default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return value


def max_per_user() -> int:
    return _setting("max_per_user", DEFAULT_MAX_PER_USER)


def open_expiry_days() -> int:
    return _setting("open_expiry_days", DEFAULT_OPEN_EXPIRY_DAYS)


def backfill_days() -> int:
    return _setting("backfill_days", DEFAULT_BACKFILL_DAYS)


def events_retention_days() -> int:
    return _setting("events_retention_days", DEFAULT_EVENTS_RETENTION_DAYS)


def feed_scan_limit() -> int:
    return _setting("feed_scan_limit", DEFAULT_FEED_SCAN_LIMIT)


BACKFILL_JOB_KIND = "artifact-follow-backfill"
log = logging.getLogger(__name__)

OUTCOMES: tuple[str, ...] = (
    "followed",
    "refreshed",
    "suppressed",
    "skipped_limit",
    "disabled",
    "skipped_agent",
    "not_available",
)


def navigation_open(headers: Mapping[str, str]) -> bool:
    if headers.get("sec-fetch-mode") != "navigate" or headers.get("sec-fetch-dest") != "document":
        return False
    if headers.get("sec-fetch-user") != "?1":
        return False
    if "origin" in headers or headers.get("sec-purpose"):
        return False
    return (headers.get("purpose") or "").strip().lower() != "prefetch"


def _enqueue_backfill(user_ids: list[str]) -> None:
    if not user_ids:
        return
    try:
        from src.personal_agent.audience import eligible_people
        from src.repositories import jobs_repo

        jobs = jobs_repo()
        for user_id in eligible_people(user_ids):
            jobs.enqueue(
                BACKFILL_JOB_KIND,
                {"user_id": user_id},
                idempotency_key=f"{BACKFILL_JOB_KIND}:{user_id}",
            )
    except Exception:
        log.warning("artifacts: could not enqueue follow backfill", exc_info=True)


def _enqueue_provision(user_ids: list[str]) -> None:
    from src.personal_agent.provisioning import enqueue_provision

    enqueue_provision(user_ids)


def follow_from_interaction(
    conn: Connection,
    *,
    user_ids: list[str],
    artifact_id: str,
    source: str,
    actor: Any,
    now: datetime | None = None,
) -> dict[str, str]:
    people = list(dict.fromkeys(str(user_id) for user_id in user_ids if user_id))
    if not people:
        return {}
    if not feature_enabled():
        return dict.fromkeys(people, "disabled")
    if is_agent_credential(actor):
        return dict.fromkeys(people, "skipped_agent")
    from src.personal_agent.audience import eligible_people
    from src.repositories import artifact_follows_repo, personal_agent_settings_repo

    eligible = set(eligible_people(people))
    follows = artifact_follows_repo()
    settings = personal_agent_settings_repo()
    moment = now or datetime.now(UTC)
    cap = max_per_user()
    expires_at = moment + timedelta(days=open_expiry_days()) if source == "open" else None
    follows.user_locks(conn, people)
    outcomes: dict[str, str] = {}
    pending_backfill: list[str] = []
    for user_id in people:
        if user_id not in eligible:
            outcomes[user_id] = "not_available"
            continue
        preferences = settings.get_in(conn, user_id)
        if not preferences["auto_follow"]:
            outcomes[user_id] = "disabled"
            continue
        existing = follows.get(conn, user_id, artifact_id)
        if existing is not None and existing["state"] == "suppressed":
            outcomes[user_id] = "suppressed"
            continue
        lapsed = existing is not None and existing["expires_at"] is not None and existing["expires_at"] <= moment
        refreshing = existing is not None and existing["state"] == "active" and not lapsed
        if not refreshing and follows.count_active(conn, user_id, moment) >= cap:
            follows.upsert(
                conn,
                user_id=user_id,
                artifact_id=artifact_id,
                source=source,
                expires_at=expires_at,
                now=moment,
                state="skipped_limit",
            )
            outcomes[user_id] = "skipped_limit"
            continue
        follows.upsert(
            conn,
            user_id=user_id,
            artifact_id=artifact_id,
            source=source,
            expires_at=expires_at,
            now=moment,
        )
        outcomes[user_id] = "refreshed" if refreshing else "followed"
        if preferences["backfill_state"] == "pending":
            pending_backfill.append(user_id)
    _enqueue_backfill(pending_backfill)
    _enqueue_provision([user_id for user_id, outcome in outcomes.items() if outcome in ("followed", "refreshed")])
    return outcomes


def follow_safely(conn: Connection, **kwargs: Any) -> dict[str, str]:
    try:
        with conn.begin_nested():
            return follow_from_interaction(conn, **kwargs)
    except Exception:
        log.warning("artifacts: automatic follow failed for artifact %s", kwargs.get("artifact_id"), exc_info=True)
        return {}


def follow_participants(
    conn: Connection,
    *,
    artifact_id: str,
    actor: Any,
    author_id: str,
    mention_ids: list[str],
    author_source: str,
) -> None:
    if not feature_enabled():
        return
    from src.repositories import artifact_follows_repo

    artifact_follows_repo().user_locks(conn, [author_id, *mention_ids])
    follow_safely(conn, user_ids=[author_id], artifact_id=artifact_id, source=author_source, actor=actor)
    if mention_ids:
        follow_safely(conn, user_ids=mention_ids, artifact_id=artifact_id, source="mention", actor=actor)


def follow_acting_user(conn: Connection, *, artifact_id: str, actor: Any, source: str) -> None:
    user_id = human_actor(actor)[0]
    if user_id:
        follow_safely(conn, user_ids=[user_id], artifact_id=artifact_id, source=source, actor=actor)


def follow_recipients(conn: Connection, artifact_id: str, diff: Any, actor: Any) -> None:
    recipients = [user_id for user_id, _level in [*diff.added, *diff.raised]]
    if recipients:
        follow_safely(conn, user_ids=recipients, artifact_id=artifact_id, source="share", actor=actor)


def follow_on_open(*, headers: Mapping[str, str], actor: Any, user: Any, artifact: dict, read_only: bool) -> str | None:
    if read_only or actor is None or user is None:
        return None
    if not feature_enabled() or not navigation_open(headers) or "authorization" in headers:
        return None
    if is_agent_credential(actor) or is_agent_credential(user):
        return None
    user_id = human_actor(actor)[0]
    if not user_id:
        return None
    from app.artifacts.access import effective_level

    if effective_level(user, artifact) is None:
        return None
    from src.repositories import artifact_follows_repo

    with artifact_follows_repo().engine.begin() as conn:
        return follow_from_interaction(
            conn, user_ids=[user_id], artifact_id=str(artifact["id"]), source="open", actor=actor
        ).get(user_id)


def follow_manual(user_id: str, artifact_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    from src.artifacts.errors import ArtifactError
    from src.personal_agent.audience import audience_decision, refusal_code
    from src.repositories import artifact_follows_repo

    eligible, reason = audience_decision(user_id)
    if not eligible:
        raise ArtifactError(
            refusal_code(reason),
            409,
            "the personal artifact agent is not available to you on this instance",
            extra={"reason": reason},
        )
    follows = artifact_follows_repo()
    moment = now or datetime.now(UTC)
    with follows.engine.begin() as conn:
        follows.user_locks(conn, [user_id])
        existing = follows.get(conn, user_id, artifact_id)
        counted = (
            existing is not None
            and existing["state"] == "active"
            and (existing["expires_at"] is None or existing["expires_at"] > moment)
        )
        if not counted and follows.count_active(conn, user_id, moment) >= max_per_user():
            raise ArtifactError(
                "follow_limit_reached",
                409,
                f"you already follow {max_per_user()} artifacts",
                hint="unfollow one first",
            )
        followed = follows.upsert(
            conn, user_id=user_id, artifact_id=artifact_id, source="manual", expires_at=None, now=moment
        )
    _enqueue_provision([user_id])
    return followed


def unfollow(user_id: str, artifact_id: str, *, create: bool = False, now: datetime | None = None) -> bool:
    from src.repositories import artifact_follows_repo

    follows = artifact_follows_repo()
    with follows.engine.begin() as conn:
        follows.user_locks(conn, [user_id])
        moment = now or datetime.now(UTC)
        if follows.get(conn, user_id, artifact_id) is None:
            if not create:
                return False
            follows.upsert(
                conn,
                user_id=user_id,
                artifact_id=artifact_id,
                source="manual",
                expires_at=None,
                now=moment,
                state="suppressed",
            )
            return True
        return follows.set_state(conn, user_id=user_id, artifact_id=artifact_id, state="suppressed", now=moment)


BACKFILL_STALE_AFTER = timedelta(hours=1)
BACKFILL_REQUEUE_LIMIT = 200
EVENTS_RETENTION_CEILING = timedelta(days=365)
_BACKFILL_SQL = """
SELECT a.id AS artifact_id, 'created' AS source, a.created_at AS at
  FROM artifacts a
 WHERE a.owner_user_id = :uid AND a.created_at >= :cutoff AND a.import_state IS NULL
UNION ALL
SELECT t.artifact_id, 'comment', t.created_at
  FROM artifact_comment_threads t
 WHERE t.author_user_id = :uid AND t.created_at >= :cutoff
UNION ALL
SELECT t.artifact_id, 'reply', r.created_at
  FROM artifact_comment_replies r
  JOIN artifact_comment_threads t ON t.id = r.thread_id
 WHERE r.author_user_id = :uid AND r.created_at >= :cutoff
UNION ALL
SELECT t.artifact_id, 'mention', m.created_at
  FROM artifact_comment_mentions m
  JOIN artifact_comment_threads t ON t.id = m.thread_id
 WHERE m.mentioned_user_id = :uid AND m.created_at >= :cutoff
UNION ALL
SELECT g.artifact_id, 'share', g.assigned_at
  FROM artifact_user_grants g
 WHERE g.user_id = :uid AND g.assigned_at >= :cutoff
"""


def _backfill_candidates(conn: Connection, user_id: str, cutoff: datetime) -> list[dict[str, Any]]:
    from src.repositories.artifact_follows_pg import stronger_source

    merged: dict[str, dict[str, Any]] = {}
    for row in conn.execute(sa.text(_BACKFILL_SQL), {"uid": user_id, "cutoff": cutoff}).mappings():
        current = merged.get(row["artifact_id"])
        if current is None:
            merged[row["artifact_id"]] = {"artifact_id": row["artifact_id"], "source": row["source"], "at": row["at"]}
            continue
        current["source"] = stronger_source(current["source"], row["source"])
        current["at"] = max(current["at"], row["at"])
    return sorted(merged.values(), key=lambda item: item["at"], reverse=True)


def backfill_follows(user_id: str, *, days: int, now: datetime) -> int:
    from src.personal_agent.audience import personal_agent_eligible

    if not personal_agent_eligible(user_id):
        return 0
    from app.artifacts.access import effective_level
    from src.repositories import artifact_follows_repo, artifacts_repo, personal_agent_settings_repo, users_repo

    follows = artifact_follows_repo()
    settings = personal_agent_settings_repo()
    artifacts = artifacts_repo()
    person = users_repo().get_by_id(user_id)
    if not person:
        return 0
    judged = {**person, "is_admin": False}
    cap = max_per_user()
    added = 0
    with follows.engine.begin() as conn:
        follows.user_locks(conn, [user_id])
        preferences = settings.get_in(conn, user_id)
        if preferences["backfill_state"] == "done" or not preferences["auto_follow"]:
            return 0
        if not conn.execute(
            sa.text("SELECT EXISTS (SELECT 1 FROM artifact_follows WHERE user_id = :uid)"), {"uid": user_id}
        ).scalar():
            return 0
        settings.claim_backfill(conn, user_id)
        for candidate in _backfill_candidates(conn, user_id, now - timedelta(days=days)):
            artifact = artifacts.get(candidate["artifact_id"])
            if artifact is None or artifact.get("created_by_agent_id") or artifact.get("status") == "trashed":
                continue
            if effective_level(judged, artifact) is None:
                continue
            existing = follows.get(conn, user_id, candidate["artifact_id"])
            if existing is not None and existing["state"] != "active":
                continue
            full = existing is None and follows.count_active(conn, user_id, now) >= cap
            follows.upsert(
                conn,
                user_id=user_id,
                artifact_id=candidate["artifact_id"],
                source=candidate["source"],
                expires_at=None,
                now=now,
                state="skipped_limit" if full else "active",
            )
            added += existing is None and not full
        settings.finish_backfill(conn, user_id, now)
    return added


def run_backfill_job(payload: dict) -> dict:
    user_id = str(payload.get("user_id") or "")
    if not user_id:
        return {"added": 0}
    return {"added": backfill_follows(user_id, days=backfill_days(), now=datetime.now(UTC))}


def run_maintenance_job(payload: dict) -> dict:
    if not feature_enabled():
        return {"purged": 0, "requeued": 0}
    from src.repositories import artifact_events_repo, personal_agent_settings_repo

    moment = datetime.now(UTC)
    from src.personal_agent.audience import audience_filter

    rule = audience_filter()
    purged = artifact_events_repo().purge_older_than(
        moment - timedelta(days=events_retention_days()),
        moment - EVENTS_RETENTION_CEILING,
        include_groups=rule.include,
        exclude_groups=rule.exclude,
        include_wins=rule.include_wins,
    )
    settings = personal_agent_settings_repo()
    stale = settings.stale_running_backfills(moment - BACKFILL_STALE_AFTER)
    waiting = settings.pending_backfills_with_follows(
        BACKFILL_REQUEUE_LIMIT,
        include_groups=rule.include,
        exclude_groups=rule.exclude,
        include_wins=rule.include_wins,
    )
    requeue = list(dict.fromkeys([*stale, *waiting]))
    settings.touch(waiting)
    _enqueue_backfill(requeue)
    return {"purged": purged, "requeued": len(requeue)}
