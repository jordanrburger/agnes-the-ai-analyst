"""Artifact comments + link resolution — main-origin REST API.

Comments are the ONE way someone who is not an Editor contributes to an
artifact (2026-09-23). Two kinds share one route set:

- a **passage** comment (``selector`` given) anchors to a quote in one
  version — what a person leaves on the review page;
- a **document** comment (no ``selector``) is Markdown up to 200 KB about one
  version (the head by default) — what an assistant sends, e.g. a complete
  suggested text.

Every thread has a status — ``open`` / ``addressed`` (in vN) /
``dismissed`` — moved by an Editor (``PATCH .../comments/{thread_id}``); the
author may withdraw their own open comment (``dismissed``).

Same gating shape everywhere: ``require_artifact_level("read")`` is the
coarse gate (404 for an artifact the caller cannot see at all), and the
service decides the rest — ``may_comment`` (the ``comments_open`` toggle and
the Commenter/Editor roles), ``may_see_all_comments`` (the
``comments_visible`` toggle), and who may move or delete a thread.

``GET /api/artifacts/by-share/{share_id}`` turns the share id in a reader
link (``https://<reader host>/p/<share_id>``) into the artifact's API id, so
"here is Pavel's link" works on every CLI command and MCP tool. Read-gated
exactly like ``GET /api/artifacts/{id}``: a caller who cannot read the
artifact gets the same ``404`` as for a share id that does not exist.

Postgres-only (A3): ``_service()`` resolves the PG-only repositories first,
so a DuckDB-backed instance answers the typed ``501``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _service, _translate
from app.api.artifacts_models import (
    ArtifactByShareResponse,
    ArtifactCommentReply,
    ArtifactCommentsResponse,
    ArtifactCommentThread,
    ArtifactMentionablePeopleResponse,
)
from app.artifacts import access
from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.artifacts.selectors import MAX_BODY_CHARS as _MAX_REPLY_CHARS
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])

_require_read = require_artifact_level("read")

#: Pydantic's own bound, a little above the service's 200 KB byte limit (a
#: character is at least one byte), so an absurd body is refused before it
#: is parsed while the precise UTF-8 byte check stays in the service.
_MAX_BODY_CHARS = 200 * 1024


class CommentCreate(BaseModel):
    body: str = Field(
        max_length=_MAX_BODY_CHARS,
        description="Markdown. A passage comment takes up to 10 000 characters, a document comment up to 200 KB.",
    )
    selector: dict | None = Field(
        default=None,
        description="{exact, prefix?, suffix?} — a passage comment anchored to this quote; omit for a document comment.",
    )
    version: int | None = Field(
        default=None, description="The version it is about; required with a selector, the head otherwise."
    )
    title: str | None = Field(default=None, max_length=200, description="A one-line label (document comments).")
    mentions: list[str] | None = Field(
        default=None,
        description="People to notify: user ids or emails of people who can read the new thread (422 mention_not_allowed otherwise).",
    )
    page_id: str | None = Field(
        default=None,
        description="The page it is about: 'home' or a page id; omit for the home page. `version` then means a revision of that page.",
    )


class ReplyCreate(BaseModel):
    # The service's own reply limit (``validate_body``), shared with the reader
    # host's reply form, so the two surfaces can never disagree again.
    body: str = Field(max_length=_MAX_REPLY_CHARS)
    mentions: list[str] | None = Field(
        default=None,
        description="People to notify: user ids or emails of people who can read this thread (422 mention_not_allowed otherwise).",
    )


class CommentStatusUpdate(BaseModel):
    status: Literal["open", "addressed", "dismissed"]
    addressed_in_version: int | None = None
    note: str | None = Field(default=None, max_length=500)


def _with_mine(row: dict, user_id: str) -> dict:
    return {**row, "mine": row.get("author_user_id") == user_id}


def _with_urls(row: dict, pub: dict, svc: Any) -> dict:
    thread_id = row["id"]
    page = row.get("page_id")
    out = {**row, "url": svc.comment_url(pub, thread_id, page_id=page)}
    if row.get("replies") is not None:
        out["replies"] = [
            {**reply, "url": svc.comment_url(pub, thread_id, reply["id"], page_id=page)} for reply in row["replies"]
        ]
    return out


@router.get("/by-share/{share_id}", response_model=ArtifactByShareResponse, response_model_exclude_unset=True)
def resolve_share_id(share_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """``{id, share_id, title, status, head_version, url}`` for the artifact
    a reader link points at — only when the caller may read it."""
    pub = svc.repo.get_by_share_id(share_id)
    if pub is None or access.effective_level(user, pub) is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return {
        "id": pub["id"],
        "share_id": pub["share_id"],
        "title": pub.get("title"),
        "status": pub.get("status"),
        "head_version": pub.get("head_version"),
        "url": svc.reader_urls(pub).get("url"),
    }


@router.get("/{artifact_id}/comments", response_model=ArtifactCommentsResponse, response_model_exclude_unset=True)
def list_comments(
    version: int | None = None,
    status: Literal["open", "addressed", "dismissed"] | None = None,
    kind: Literal["passage", "document"] | None = None,
    origin: Literal["comment", "form"] | None = None,
    page_id: str | None = Query(default=None, description="The page; the home page when omitted."),
    all_pages: bool = Query(default=False, description="Every page the caller may open instead of one."),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """The threads of one page the caller may see (all of them, or only their
    own while comments are not visible to everyone — ``scope``), per-status
    ``counts`` for that page, and ``may_comment``. ``page_id`` omitted means
    the home page."""
    user, pub, level = ctx
    try:
        out = svc.list_comments(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            version_number=version,
            status=status,
            kind=kind,
            origin=origin,
            page_id=page_id,
            all_pages=all_pages,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    uid = human_id(user)
    out["data"] = [_with_urls(_with_mine(row, uid), pub, svc) for row in out["data"]]
    return out


@router.get(
    "/{artifact_id}/comments/mentionable",
    response_model=ArtifactMentionablePeopleResponse,
    response_model_exclude_unset=True,
)
def mentionable_people(
    q: str = Query(..., min_length=1, max_length=64),
    thread: str | None = Query(default=None, max_length=64),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """People matching ``q`` who can read ``thread`` (or a new thread). Backs the ``@`` autocomplete."""
    user, pub, level = ctx
    try:
        people = svc.mentionable_people(
            actor=_actor(user, level=level), artifact_id=pub["id"], query=q, thread_id=thread
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"data": people}


@router.post(
    "/{artifact_id}/comments", status_code=201, response_model=ArtifactCommentThread, response_model_exclude_unset=True
)
def create_comment(body: CommentCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        thread = svc.create_comment(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            body=body.body,
            selector=body.selector,
            version_number=body.version,
            title=body.title,
            mentions=body.mentions,
            page_id=body.page_id,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    # Says more than the middleware can: which thread, which kind, which
    # version and how big — never the body, the quote or the title.
    log_safe(
        user_id=human_id(user),
        action="artifact.comment.create",
        resource=pub["id"],
        params={
            "thread_id": thread["id"],
            "kind": thread["kind"],
            "page_id": thread["page_id"],
            "version": thread["version_number"],
            "bytes": len(body.body.encode("utf-8")),
            "mentions": len(thread.get("mentions") or []),
        },
    )
    # Where it landed, by title and link: an agent confirming "thread pct_…"
    # sent a reader looking on the wrong document (#2983). Creation only —
    # a listed thread is unchanged.
    return {
        **_with_mine(thread, human_id(user)),
        "artifact_title": pub.get("title"),
        "url": svc.comment_url(pub, thread["id"], page_id=thread.get("page_id")),
    }


@router.get(
    "/{artifact_id}/comments/{thread_id}", response_model=ArtifactCommentThread, response_model_exclude_unset=True
)
def get_comment(thread_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        thread = svc.get_comment(actor=_actor(user, level=level), artifact_id=pub["id"], thread_id=thread_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return _with_urls(_with_mine(thread, human_id(user)), pub, svc)


@router.post(
    "/{artifact_id}/comments/{thread_id}/replies",
    status_code=201,
    response_model=ArtifactCommentReply,
    response_model_exclude_unset=True,
)
def reply_to_thread(
    thread_id: str, body: ReplyCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        reply = svc.reply(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            thread_id=thread_id,
            body=body.body,
            mentions=body.mentions,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.comment.reply",
        resource=pub["id"],
        params={"thread_id": thread_id, "mentions": len(reply.get("mentions") or [])},
    )
    # Where it landed: the head's review page focused on the thread (the
    # composer there posts to the head, so the link never opens an older
    # version). The reply already proved the thread visible to this caller.
    return {
        **reply,
        "artifact_title": pub.get("title"),
        "url": svc.comment_url(pub, thread_id, reply["id"], page_id=reply.get("page_id")),
    }


@router.patch(
    "/{artifact_id}/comments/{thread_id}", response_model=ArtifactCommentThread, response_model_exclude_unset=True
)
def set_comment_status(
    thread_id: str, body: CommentStatusUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Editors: ``addressed`` (with ``addressed_in_version``), ``dismissed``
    (optional ``note``) or back to ``open``. The author: only ``dismissed``
    on their own OPEN comment — a withdrawal."""
    user, pub, level = ctx
    try:
        thread = svc.set_comment_status(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            thread_id=thread_id,
            status=body.status,
            addressed_in_version=body.addressed_in_version,
            note=body.note,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.comment.status",
        resource=pub["id"],
        params={
            "thread_id": thread_id,
            "status": thread["status"],
            "addressed_in_version": thread.get("addressed_in_version"),
        },
    )
    return _with_mine(thread, human_id(user))


@router.delete("/{artifact_id}/comments/{thread_id}", status_code=204)
def delete_thread(thread_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.delete_thread(actor=_actor(user, level=level), artifact_id=pub["id"], thread_id=thread_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user), action="artifact.comment.delete", resource=pub["id"], params={"thread_id": thread_id}
    )


__all__ = ["router"]
