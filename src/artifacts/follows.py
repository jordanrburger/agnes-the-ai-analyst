from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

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

OUTCOMES: tuple[str, ...] = ("followed", "refreshed", "suppressed", "skipped_limit", "disabled", "skipped_agent")


def navigation_open(headers: Mapping[str, str]) -> bool:
    if headers.get("sec-fetch-mode") != "navigate" or headers.get("sec-fetch-dest") != "document":
        return False
    if "origin" in headers or headers.get("sec-purpose"):
        return False
    return (headers.get("purpose") or "").strip().lower() != "prefetch"


def _enqueue_backfill(user_ids: list[str]) -> None:
    if not user_ids:
        return
    try:
        from src.repositories import jobs_repo

        jobs = jobs_repo()
        for user_id in user_ids:
            jobs.enqueue(
                BACKFILL_JOB_KIND,
                {"user_id": user_id},
                idempotency_key=f"{BACKFILL_JOB_KIND}:{user_id}",
            )
    except Exception:
        log.warning("artifacts: could not enqueue follow backfill", exc_info=True)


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
    from src.repositories import artifact_follows_repo, personal_agent_settings_repo

    follows = artifact_follows_repo()
    settings = personal_agent_settings_repo()
    moment = now or datetime.now(UTC)
    cap = max_per_user()
    expires_at = moment + timedelta(days=open_expiry_days()) if source == "open" else None
    follows.user_locks(conn, people)
    outcomes: dict[str, str] = {}
    pending_backfill: list[str] = []
    for user_id in people:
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
    if not feature_enabled() or not navigation_open(headers):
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
    from src.repositories import artifact_follows_repo

    follows = artifact_follows_repo()
    moment = now or datetime.now(UTC)
    with follows.engine.begin() as conn:
        follows.user_locks(conn, [user_id])
        existing = follows.get(conn, user_id, artifact_id)
        counted = existing is not None and existing["state"] == "active"
        if not counted and follows.count_active(conn, user_id, moment) >= max_per_user():
            raise ArtifactError(
                "follow_limit_reached",
                409,
                f"you already follow {max_per_user()} artifacts",
                hint="unfollow one first",
            )
        return follows.upsert(
            conn, user_id=user_id, artifact_id=artifact_id, source="manual", expires_at=None, now=moment
        )


def unfollow(user_id: str, artifact_id: str, *, now: datetime | None = None) -> bool:
    from src.repositories import artifact_follows_repo

    follows = artifact_follows_repo()
    with follows.engine.begin() as conn:
        follows.user_locks(conn, [user_id])
        return follows.set_state(
            conn, user_id=user_id, artifact_id=artifact_id, state="suppressed", now=now or datetime.now(UTC)
        )
