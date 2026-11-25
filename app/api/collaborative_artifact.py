from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.chat_channel_contributions import _seat, require_shared_context_enabled
from app.api.chat_channels import require_channels_enabled
from app.api.collaborative_sessions import require_collaborative_sessions_enabled
from app.artifacts.access import at_least, effective_level
from app.auth.access import require_agent_profiles_enabled
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe
from src.chat_channels import collaborative as cs
from src.chat_channels import contributions as cc
from src.request_memo import request_memo_scope

logger = logging.getLogger(__name__)

READ_CHARS = 4000
TITLE_MAX_CHARS = 500
SUMMARY_MAX_CHARS = 2000
NOTE_MAX_CHARS = 500

router = APIRouter(
    prefix="/api/v1",
    tags=["collaborative-sessions"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_channels_enabled),
        Depends(require_agent_profiles_enabled),
        Depends(require_shared_context_enabled),
        Depends(require_collaborative_sessions_enabled),
    ],
)

Format = Literal["markdown", "html"]


class SessionArtifactOut(BaseModel):
    source: Literal["server"] = "server"
    artifact_id: str
    title: str
    version: int
    url: str | None = None
    summary: str | None = None
    representation: str
    total_chars: int
    truncated: bool
    content: str
    notice: str


class SessionArtifactCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_MAX_CHARS)
    content: str = Field(min_length=1)
    format: Format = "markdown"
    markdown_source: str | None = None
    summary: str | None = Field(default=None, max_length=SUMMARY_MAX_CHARS)


class SessionArtifactUpdateBody(BaseModel):
    content: str = Field(min_length=1)
    format: Format = "markdown"
    markdown_source: str | None = None
    summary: str | None = Field(default=None, max_length=SUMMARY_MAX_CHARS)
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX_CHARS)
    note: str | None = Field(default=None, max_length=NOTE_MAX_CHARS)
    base_version: int | None = Field(default=None, ge=1)


class SessionArtifactWrittenOut(BaseModel):
    source: Literal["server"] = "server"
    artifact_id: str
    title: str
    version: int
    url: str | None = None
    author_user_id: str
    editors_granted: list[str] = Field(default_factory=list)


def _error(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _from_artifact(exc: ArtifactError) -> HTTPException:
    detail: dict[str, Any] = {**exc.extra, "code": exc.code, "message": exc.message}
    if exc.hint:
        detail["hint"] = exc.hint
    return HTTPException(status_code=exc.status, detail=detail)


def _collab_seat(seat: tuple[Any, dict] = Depends(_seat)) -> tuple[Any, dict]:
    principal, channel = seat
    if not cc.is_collaborative(channel):
        raise _error(409, "channel_not_collaborative")
    return principal, channel


def _main_only(principal: Any, channel: dict) -> None:
    if principal.thread_id != channel.get("main_thread_id"):
        raise _error(409, "main_session_only")


def _asker(principal: Any, channel: dict) -> dict:
    from src.repositories import chat_channel_repo, users_repo

    user = users_repo().get_by_id(str(principal.actor_user_id or ""))
    if (
        user is None
        or not bool(user.get("active", True))
        or chat_channel_repo().get_member(channel["id"], user["id"]) is None
    ):
        raise _error(403, "artifact_access_denied")
    return {**user, "is_admin": False}


def _content(text: str, fmt: str, markdown_source: str | None) -> dict:
    from app.api.artifacts import _content_of

    if fmt == "html":
        return _content_of(text, None, markdown_source)
    return _content_of(None, text, None)


def _url(svc: Any, artifact: dict) -> str | None:
    return svc.reader_urls(artifact).get("url")


@router.get("/channel-seat/collab/artifact", response_model=SessionArtifactOut)
def seat_session_artifact(seat: tuple[Any, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent only (a seat token): the Collaborative Session's artifact as the member whose message started this turn may read it: its id, title, head version, link, the head version's summary and the first 4000 characters of its text (the author's Markdown, else a conversion), fenced as untrusted author content. `404 collaborative_session_has_no_artifact`, `403 artifact_access_denied` when that member cannot read it, `409 channel_not_collaborative`."""
    from app.api.artifacts import _service
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, fence_untrusted, read_content
    from src.artifacts.code_review import as_seen_at

    principal, channel = seat
    artifact = cs.session_artifact(channel)
    if artifact is None:
        raise _error(404, "collaborative_session_has_no_artifact")
    asker = _asker(principal, channel)
    level = effective_level(asker, artifact)
    if level is None:
        raise _error(403, "artifact_access_denied")
    svc = _service()
    try:
        page = read_content(svc, artifact, level, version=None, limit=READ_CHARS, client_key=asker["id"])
    except ArtifactError as exc:
        raise _from_artifact(exc) from exc
    log_safe(
        user_id=asker["id"],
        action="collaborative_session.artifact_read",
        resource=f"artifact:{artifact['id']}",
        params={"collaborative_session_id": channel["id"], "turn_id": principal.turn_id},
    )
    return {
        "source": "server",
        "artifact_id": artifact["id"],
        "title": page["title"],
        "version": page["version"],
        "url": page["url"],
        "summary": svc.head_summary(as_seen_at(artifact, level))["head_summary"],
        "representation": page["representation"],
        "total_chars": page["total_chars"],
        "truncated": page["truncated"],
        "content": fence_untrusted(page["content"]),
        "notice": UNTRUSTED_CONTENT_NOTICE,
    }


@router.post("/channel-seat/collab/artifact", response_model=SessionArtifactWrittenOut, status_code=201)
def seat_session_artifact_create(
    body: SessionArtifactCreateBody, seat: tuple[Any, dict] = Depends(_collab_seat)
) -> dict:
    """For the session's agent in the main session only: create the Collaborative Session's artifact when it has none. The artifact is created as the member whose message started this turn (owner and author of version 1, never the agent), visible only to the people it is shared with, and every current member gets editor access. `content` is Markdown, or HTML with `format: "html"` (then send `markdown_source` too). `409 collaborative_session_artifact_exists` with its `artifact_id`, `409 main_session_only`, `403 artifact_access_denied`, `409 channel_not_collaborative`, and the artifact service's own refusals by their `code`."""
    from app.api.artifacts import _actor, _service
    from app.instance_config import artifacts_config
    from src.repositories import chat_channel_repo

    principal, channel = seat
    _main_only(principal, channel)
    if channel.get("artifact_id"):
        raise _error(409, "collaborative_session_artifact_exists", artifact_id=channel["artifact_id"])
    asker = _asker(principal, channel)
    svc = _service()
    try:
        pub = svc.create(
            actor=_actor(asker),
            title=body.title,
            content=_content(body.content, body.format, body.markdown_source),
            visibility="instance",
            instance_audience="shared",
            reader_menu=bool(artifacts_config()["reader_menu_default"]),
            password=None,
            design_system_ref=None,
            summary=body.summary,
        )
    except ArtifactError as exc:
        raise _from_artifact(exc) from exc
    if not cs.set_session_artifact(channel, pub["id"]):
        try:
            svc.trash(actor=_actor(asker), artifact_id=pub["id"])
        except ArtifactError:
            logger.warning("collaborative session %s: could not trash the extra artifact %s", channel["id"], pub["id"])
        current = (chat_channel_repo().get_channel(channel["id"]) or {}).get("artifact_id")
        raise _error(409, "collaborative_session_artifact_exists", artifact_id=current)
    granted = cs.grant_artifact_access_to_members({**channel, "artifact_id": pub["id"]})
    log_safe(
        user_id=asker["id"],
        action="artifact.create",
        resource=pub["id"],
        params={"visibility": pub["visibility"], "source_type": pub.get("source_type")},
    )
    log_safe(
        user_id=asker["id"],
        action="collaborative_session.artifact_create",
        resource=f"chat_channel:{channel['id']}",
        params={
            "artifact_id": pub["id"],
            "turn_id": principal.turn_id,
            "agent_id": principal.agent_id,
            "editors_granted": granted,
        },
    )
    return {
        "source": "server",
        "artifact_id": pub["id"],
        "title": str(pub.get("title") or body.title),
        "version": int(pub.get("head_version") or 1),
        "url": _url(svc, pub),
        "author_user_id": asker["id"],
        "editors_granted": granted,
    }


@router.put("/channel-seat/collab/artifact", response_model=SessionArtifactWrittenOut)
def seat_session_artifact_update(
    body: SessionArtifactUpdateBody, seat: tuple[Any, dict] = Depends(_collab_seat)
) -> dict:
    """For the session's agent in the main session only: publish a new version of the Collaborative Session's artifact as the member whose message started this turn (the version's author, never the agent). `content` replaces the document, Markdown or HTML as on create; `title` renames it; `note` says what changed. `base_version` (the `version` the agent read) refuses with `409 base_not_head` naming the current head when someone published since; left out, the new version builds on the head. `404 collaborative_session_has_no_artifact`, `403 artifact_access_denied` when that member may not edit it, `409 main_session_only`, `409 channel_not_collaborative`, and the artifact service's own refusals by their `code` (`409 finalized`, …)."""
    from app.api.artifacts import _actor, _service
    from src.repositories import artifacts_repo

    principal, channel = seat
    _main_only(principal, channel)
    artifact = cs.session_artifact(channel)
    if artifact is None:
        raise _error(404, "collaborative_session_has_no_artifact")
    asker = _asker(principal, channel)
    level = effective_level(asker, artifact)
    if not at_least(level, "manage"):
        raise _error(403, "artifact_access_denied")
    svc = _service()
    try:
        written = svc.submit_version(
            actor=_actor(asker, level=level),
            artifact_id=artifact["id"],
            content=_content(body.content, body.format, body.markdown_source),
            note=body.note,
            base_version=body.base_version or artifact.get("head_version"),
            title=body.title,
            design_system_ref=None,
            summary=body.summary,
            require_head=body.base_version is not None,
        )
    except ArtifactError as exc:
        raise _from_artifact(exc) from exc
    current = artifacts_repo().get(artifact["id"]) or artifact
    log_safe(
        user_id=asker["id"],
        action="artifact.version.submit",
        resource=artifact["id"],
        params={"number": written["number"], "state": written["state"]},
    )
    log_safe(
        user_id=asker["id"],
        action="collaborative_session.artifact_update",
        resource=f"chat_channel:{channel['id']}",
        params={
            "artifact_id": artifact["id"],
            "version": written["number"],
            "turn_id": principal.turn_id,
            "agent_id": principal.agent_id,
        },
    )
    return {
        "source": "server",
        "artifact_id": artifact["id"],
        "title": str(current.get("title") or ""),
        "version": int(written["number"]),
        "url": _url(svc, current),
        "author_user_id": asker["id"],
    }
