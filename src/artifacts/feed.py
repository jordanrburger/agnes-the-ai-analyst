from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.artifacts.follows import feed_scan_limit, max_per_user
from src.artifacts.lifecycle import status_enabled

FOLLOW_STATES_SHOWN: tuple[str, ...] = ("active", "skipped_limit")
THREAD_KINDS = frozenset({"comment", "mention"})


def _judged(user: dict) -> dict:
    return {**user, "is_admin": False}


def artifact_url(artifact: dict) -> str | None:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for

    return reader_urls_for(artifact, artifacts_config()).get("url")


class _Access:
    def __init__(self, user: dict) -> None:
        self.user_id = str(user["id"])
        self.judged = _judged(user)
        self.artifacts: dict[str, dict | None] = {}
        self.threads: dict[tuple[str, str], bool] = {}

    def artifact(self, artifact_id: str) -> dict | None:
        from app.artifacts.access import effective_level
        from src.repositories import artifacts_repo

        if artifact_id not in self.artifacts:
            found = artifacts_repo().get(artifact_id)
            readable = found is not None and effective_level(self.judged, found) is not None
            self.artifacts[artifact_id] = found if readable else None
        return self.artifacts[artifact_id]

    def thread(self, artifact: dict, thread_id: str | None) -> bool:
        from app.artifacts.access import effective_level, may_see_all_comments
        from src.repositories import artifact_comments_repo

        if not thread_id:
            return False
        key = (str(artifact["id"]), thread_id)
        if key not in self.threads:
            row = artifact_comments_repo().get_thread(thread_id)
            level = effective_level(self.judged, artifact)
            self.threads[key] = (
                row is not None
                and str(row["artifact_id"]) == str(artifact["id"])
                and level is not None
                and (
                    may_see_all_comments(level, artifact)
                    or (row.get("author_user_id") is not None and str(row["author_user_id"]) == self.user_id)
                )
            )
        return self.threads[key]


def _shape(event: dict, artifact: dict) -> dict[str, Any]:
    return {
        "event_id": event["event_id"],
        "position": event["position"],
        "kind": event["kind"],
        "audience": event["audience"],
        "artifact_id": artifact["id"],
        "artifact_title": artifact.get("title"),
        "artifact_url": artifact_url(artifact),
        "actor_user_id": event["actor_user_id"],
        "actor_agent_id": event["actor_agent_id"],
        "thread_id": event["thread_id"],
        "comment_id": event["comment_id"],
        "detail": _with_guest_name(event["detail"]),
        "created_at": event["created_at"],
    }


def _with_guest_name(detail: Any) -> Any:
    guest_id = detail.get("author_guest_id") if isinstance(detail, dict) else None
    if not guest_id:
        return detail
    from src.artifacts.guests import guest_labels

    return {**detail, "author_guest_name": guest_labels([guest_id]).get(str(guest_id), "A guest")}


def authorized_feed(user: dict, *, after: int, limit: int) -> dict[str, Any]:
    from src.repositories import artifact_events_repo

    access = _Access(user)
    candidates = artifact_events_repo().candidates_for_user(
        access.user_id, after_position=after, scan_limit=feed_scan_limit()
    )
    delivered: list[dict[str, Any]] = []
    next_after = after
    status_on = status_enabled()
    for event in candidates:
        next_after = int(event["position"])
        if event["kind"] == "status" and not status_on:
            continue
        artifact = access.artifact(event["artifact_id"])
        if artifact is None:
            continue
        if event["actor_user_id"] is not None and str(event["actor_user_id"]) == access.user_id:
            continue
        if event["kind"] in THREAD_KINDS and not access.thread(artifact, event["thread_id"]):
            continue
        delivered.append(_shape(event, artifact))
        if len(delivered) >= limit:
            break
    return {"events": delivered, "next_after": next_after}


def authorized_follows(user: dict, *, now: datetime | None = None) -> dict[str, Any]:
    from src.repositories import artifact_follows_repo

    moment = now or datetime.now(UTC)
    access = _Access(user)
    active: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in artifact_follows_repo().list_for_user(access.user_id, now=moment, states=FOLLOW_STATES_SHOWN):
        artifact = access.artifact(row["artifact_id"])
        if artifact is None:
            continue
        shaped = {
            "artifact_id": artifact["id"],
            "title": artifact.get("title"),
            "url": artifact_url(artifact),
            "source": row["source"],
            "state": row["state"],
            "expires_at": row["expires_at"],
        }
        (active if row["state"] == "active" else skipped).append(shaped)
    return {"follows": active, "count": len(active), "limit": max_per_user(), "skipped": skipped}
