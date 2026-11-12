from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts.follows import feature_enabled
from src.artifacts.identity import human_actor
from src.repositories.artifact_events_pg import SEQUENCE_BATCH

log = logging.getLogger(__name__)

KINDS: tuple[str, ...] = ("version", "status", "comment", "mention", "share")
AUDIENCES: tuple[str, ...] = ("followers", "recipient")
SEQUENCE_JOB_KIND = "artifact-event-sequence"


def build_event(
    *,
    artifact_id: str,
    kind: str,
    audience: str,
    actor: Any,
    target_user_id: str | None = None,
    thread_id: str | None = None,
    comment_id: str | None = None,
    source_ref: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not feature_enabled():
        return None
    if kind not in KINDS or audience not in AUDIENCES:
        raise ValueError(f"unknown artifact event: {kind}/{audience}")
    user_id, agent_id = human_actor(actor)
    return {
        "artifact_id": artifact_id,
        "kind": kind,
        "audience": audience,
        "actor_user_id": user_id,
        "actor_agent_id": agent_id,
        "target_user_id": target_user_id,
        "thread_id": thread_id,
        "comment_id": comment_id,
        "source_ref": source_ref,
        "detail": detail or {},
    }


def write_event(conn: Connection, event: dict[str, Any] | None) -> str | None:
    if event is None:
        return None
    from src.repositories import artifact_events_repo

    return artifact_events_repo().insert(conn, event)


def record_event(
    conn: Connection,
    *,
    artifact_id: str,
    kind: str,
    audience: str,
    actor: Any,
    target_user_id: str | None = None,
    thread_id: str | None = None,
    comment_id: str | None = None,
    source_ref: str | None = None,
    detail: dict[str, Any] | None = None,
) -> str | None:
    return write_event(
        conn,
        build_event(
            artifact_id=artifact_id,
            kind=kind,
            audience=audience,
            actor=actor,
            target_user_id=target_user_id,
            thread_id=thread_id,
            comment_id=comment_id,
            source_ref=source_ref,
            detail=detail,
        ),
    )


def record_share_events(
    conn: Connection, artifact_id: str, diff: Any, actor: Any
) -> tuple[dict[str, str], frozenset[str]]:
    from src.personal_agent.notices import open_notice

    recorded: dict[str, str] = {}
    owned: set[str] = set()
    actor_user_id, _agent_id = human_actor(actor)
    for user_id, level in [*diff.added, *diff.raised]:
        written = record_event(
            conn,
            artifact_id=artifact_id,
            kind="share",
            audience="recipient",
            actor=actor,
            target_user_id=user_id,
            source_ref=f"share:{artifact_id}:{user_id}:{level}",
            detail={"level": level},
        )
        if written is None:
            continue
        recorded[user_id] = written
        if open_notice(
            conn,
            user_id=user_id,
            event_id=written,
            kind="share",
            artifact_id=artifact_id,
            actor_user_id=actor_user_id,
            level=level,
        ):
            owned.add(user_id)
    return recorded, frozenset(owned)


def assign_positions() -> int:
    from src.repositories import artifact_events_repo

    total = 0
    repo = artifact_events_repo()
    while True:
        stamped = repo.assign_positions()
        total += stamped
        if stamped < SEQUENCE_BATCH:
            return total


def enqueue_sequencer() -> None:
    if not feature_enabled():
        return
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue(SEQUENCE_JOB_KIND, {}, idempotency_key=SEQUENCE_JOB_KIND)
    except Exception:
        log.exception("artifacts: could not enqueue the event sequencer")


def run_sequence_job(payload: dict) -> dict:
    return {"positioned": assign_positions()}
