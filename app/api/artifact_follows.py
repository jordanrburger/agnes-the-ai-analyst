"""Artifact follows and the event feed — the signed-in person's own interest list.

A follow is created by interaction (see ``src/artifacts/follows.py``) or by hand
here; the feed answers "events on artifacts I follow since position N" through
``src.artifacts.feed.authorized_feed``, the one place access is re-checked.

Every route is person-only: an agent credential gets ``403
follow_requires_user_credential``, reads included. With the
``personal_artifact_agent`` switch off every route answers ``409
personal_artifact_agent_disabled``. Postgres-only: a DuckDB-backed instance
answers the typed ``501``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.artifacts.access import effective_level, human_id, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts import feed, follows
from src.artifacts.errors import ArtifactError
from src.artifacts.identity import is_agent_credential
from src.audit_helpers import log_safe

router = APIRouter(tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class FollowCreate(BaseModel):
    artifact: str = Field(max_length=200, description="The artifact's id or share id.")


class FollowItem(BaseModel):
    artifact_id: str
    title: str | None = None
    url: str | None = None
    source: str
    state: str
    expires_at: datetime | None = None


class FollowsResponse(BaseModel):
    follows: list[FollowItem]
    count: int
    limit: int
    skipped: list[FollowItem]


class FeedEvent(BaseModel):
    event_id: str
    position: int
    kind: str
    audience: str
    artifact_id: str
    artifact_title: str | None = None
    artifact_url: str | None = None
    actor_user_id: str | None = None
    actor_agent_id: str | None = None
    thread_id: str | None = None
    comment_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class FeedResponse(BaseModel):
    events: list[FeedEvent]
    next_after: int


class PersonalAgentSettings(BaseModel):
    auto_follow: bool
    digest_local_time: str
    timezone: str | None = None
    backfill_state: str
    backfill_done_at: datetime | None = None


class PersonalAgentSettingsUpdate(BaseModel):
    auto_follow: bool | None = None
    digest_local_time: str | None = Field(default=None, description="Local time of the daily digest, HH:MM.")
    timezone: str | None = Field(default=None, description="IANA time zone name, e.g. Europe/Prague.")


def _person(user: Any = Depends(get_current_user)) -> dict:
    from src.repositories import artifact_follows_repo

    artifact_follows_repo()
    if is_agent_credential(user):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "follow_requires_user_credential",
                "message": "follows and the event feed belong to a person, not to an agent credential",
            },
        )
    if not follows.feature_enabled():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "personal_artifact_agent_disabled",
                "message": "the personal artifact agent is switched off on this instance",
            },
        )
    return user


def _settings_out(row: dict) -> dict:
    return {
        "auto_follow": row["auto_follow"],
        "digest_local_time": row["digest_local_time"],
        "timezone": row["timezone"],
        "backfill_state": row["backfill_state"],
        "backfill_done_at": row["backfill_done_at"],
    }


def _resolve_artifact(user: dict, reference: str) -> dict:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    artifact = repo.get(reference) or repo.get_by_share_id(reference)
    judged = {**user, "is_admin": False}
    if artifact is None or effective_level(judged, artifact) is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return artifact


@router.get("/api/me/artifact-follows", response_model=FollowsResponse)
def list_follows(user: dict = Depends(_person)) -> dict:
    """The artifacts you follow, why, and what was not followed at the limit."""
    return feed.authorized_follows(user)


@router.post("/api/me/artifact-follows", status_code=201, response_model=FollowItem)
def add_follow(body: FollowCreate, user: dict = Depends(_person)) -> dict:
    """Follow an artifact by hand. This also clears an earlier unfollow."""
    artifact = _resolve_artifact(user, body.artifact)
    try:
        row = follows.follow_manual(human_id(user), str(artifact["id"]))
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    log_safe(user_id=human_id(user), action="artifact.follow.add", resource=str(artifact["id"]), params={})
    return {
        "artifact_id": artifact["id"],
        "title": artifact.get("title"),
        "url": feed.artifact_url(artifact),
        "source": row["source"],
        "state": row["state"],
        "expires_at": row["expires_at"],
    }


@router.delete("/api/me/artifact-follows/{artifact_id}", status_code=204)
def remove_follow(artifact_id: str, user: dict = Depends(_person)) -> None:
    """Unfollow an artifact. Events not yet delivered for it are cancelled and automatic following stays off for it."""
    from src.repositories import artifacts_repo

    found = artifacts_repo().get(artifact_id)
    readable = found is not None and effective_level({**user, "is_admin": False}, found) is not None
    changed = follows.unfollow(human_id(user), artifact_id, create=readable)
    log_safe(user_id=human_id(user), action="artifact.follow.remove", resource=artifact_id, params={"changed": changed})


@router.get("/api/me/artifact-events", response_model=FeedResponse)
def list_events(
    after: int = Query(0, ge=0, description="Return events positioned after this cursor."),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(_person),
) -> dict:
    """Events on artifacts you follow (and mentions and shares addressed to you) after a cursor, minus your own actions."""
    return feed.authorized_feed(user, after=after, limit=limit)


@router.get("/api/me/personal-agent/settings", response_model=PersonalAgentSettings)
def get_settings(user: dict = Depends(_person)) -> dict:
    """Your personal artifact agent settings."""
    from src.repositories import personal_agent_settings_repo

    return _settings_out(personal_agent_settings_repo().get(human_id(user)))


@router.patch("/api/me/personal-agent/settings", response_model=PersonalAgentSettings)
def update_settings(body: PersonalAgentSettingsUpdate, user: dict = Depends(_person)) -> dict:
    """Change automatic following, the digest time or the time zone."""
    from src.repositories import personal_agent_settings_repo

    fields = body.model_dump(exclude_unset=True)
    if fields.get("auto_follow") is None:
        fields.pop("auto_follow", None)
    if "digest_local_time" in fields and not _TIME.match(fields["digest_local_time"] or ""):
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_digest_time", "message": "digest_local_time must be HH:MM, 00:00 to 23:59"},
        )
    if "timezone" in fields and not fields["timezone"]:
        fields["timezone"] = None
    zone = fields.get("timezone")
    if zone:
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_timezone", "message": "timezone must be an IANA name, e.g. Europe/Prague"},
            ) from exc
    row = personal_agent_settings_repo().update(human_id(user), **fields)
    log_safe(
        user_id=human_id(user),
        action="personal_agent.settings.update",
        resource=human_id(user),
        params={"fields": sorted(fields)},
    )
    return _settings_out(row)


__all__ = ["router"]
