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

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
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
from app.instance_config import get_instance_brand_short
from src.artifacts import lifecycle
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


class CommentImage(BaseModel):
    sha256: str
    marker: str = Field(
        description="`agnes-asset:<sha256>`: write it into the comment as `![alt](agnes-asset:<sha256>)`."
    )
    media_type: str
    size: int


class ReactionSet(BaseModel):
    comment_id: str = Field(
        max_length=64, description="The thread's id for its opening comment, or the id of one of its replies."
    )
    reaction: Literal["up", "down", "heart"] | None = Field(
        description="Your reaction; `null` takes yours back. One per person per comment, a new one replaces it."
    )


class CommentStatusUpdate(BaseModel):
    status: Literal["open", "addressed", "dismissed"]
    addressed_in_version: int | None = None
    note: str | None = Field(default=None, max_length=500)


def _with_mine(row: dict, user_id: str) -> dict:
    out = {**row, "mine": bool(user_id) and row.get("author_user_id") == user_id}
    if isinstance(row.get("replies"), list):
        out["replies"] = [
            {**reply, "mine": bool(user_id) and reply.get("author_user_id") == user_id} for reply in row["replies"]
        ]
    return out


def _with_urls(row: dict, pub: dict, svc: Any) -> dict:
    thread_id = row["id"]
    page = row.get("page_id")
    out = {**row, "url": svc.comment_url(pub, thread_id, page_id=page)}
    if row.get("replies") is not None:
        out["replies"] = [
            {**reply, "url": svc.comment_url(pub, thread_id, reply["id"], page_id=page)} for reply in row["replies"]
        ]
    return out


def _stale_anchors(svc: Any, pub: dict, threads: list[dict]) -> dict[str, bool]:
    groups: dict[str | None, list[dict]] = {}
    for row in threads:
        if row.get("selector"):
            page = row.get("page_id")
            groups.setdefault(None if page in (None, "home") else page, []).append(row)
    stale: dict[str, bool] = {}
    for page_id, rows in groups.items():
        revision = (svc.repo.get(pub["id"]) or pub).get("head_version") if page_id is None else None
        try:
            found = svc.anchor_resolutions(pub["id"], page_id, revision, rows)
        except ArtifactError:
            continue
        for row in rows:
            seen = (found or {}).get(str(row["id"]))
            if seen is not None:
                stale[row["id"]] = seen["state"] != "found"
    return stale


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
        "status": lifecycle.visible_status(pub.get("status")),
        "head_version": pub.get("head_version"),
        "url": svc.reader_urls(pub).get("url"),
        "share_url": svc.reader_urls(pub).get("share_url"),
    }


@router.get("/by-code/{words}", response_model=ArtifactByShareResponse, response_model_exclude_unset=True)
async def resolve_link_words(
    request: Request,
    words: str,
    origin: str | None = None,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> Any:
    """``{id, share_id, title, status, head_version, url, share_url}`` for the
    artifact a readable link (``https://<main host>/a/<words>``) points at,
    only when the caller may read it. Draws from the same slowdown as the
    link itself; a slowed-down caller gets ``429`` with ``Retry-After``.

    ``origin`` is the link's own ``scheme://host``. A link of another
    instance answers ``404`` with ``other_instance_link`` rather than
    resolving the same four words here; the caller cannot always tell,
    because a chat sandbox reaches this server through a loopback relay."""
    from starlette.concurrency import run_in_threadpool

    from app.artifacts import link_throttle

    own = await run_in_threadpool(_own_origin) if origin is not None else ""
    if origin is not None and (not own or _safe_origin(origin) != own):
        return JSONResponse(
            {
                "detail": {
                    "error": "other_instance_link",
                    "message": f"{origin} is not a readable link of this {get_instance_brand_short()} instance ({own or 'no public URL set'})",
                }
            },
            status_code=404,
        )
    if not await link_throttle.admit(request, user):
        return JSONResponse(
            {"detail": {"error": "too_many_requests"}},
            status_code=429,
            headers={"Retry-After": str(link_throttle.RETRY_AFTER_S)},
        )
    body = await run_in_threadpool(_resolve_link_words, words, user, svc)
    if origin is not None:
        body["origin_checked"] = True
    return body


def _own_origin() -> str:
    from app.auth.public_url import shareable_origin

    return _safe_origin(shareable_origin() or "")


def _safe_origin(value: str) -> str:
    from src.artifacts.refs import link_origin

    try:
        return link_origin(value)
    except ValueError:
        return ""


def _link_words_level(user: Any, pub: dict) -> str | None:
    level = access.effective_level(user, pub)
    if level is not None or pub.get("head_version") is None:
        return level
    return access.agent_read_level(user, pub, str(pub["share_id"]))


def _resolve_link_words(words: str, user: Any, svc: Any) -> dict:
    from src.artifacts.link_words import normalize

    canonical = normalize(words)
    pub = svc.repo.get_by_link_words(canonical) if canonical else None
    readable = pub is not None and pub.get("status") != "trashed" and _link_words_level(user, pub) is not None
    log_safe(
        user_id=human_id(user),
        action="artifact.read",
        resource=str(pub["id"]) if pub is not None and readable else "artifact_link",
        params={"via": "readable_link_api", "found": readable},
    )
    if pub is None or not readable:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    urls = svc.reader_urls(pub)
    return {
        "id": pub["id"],
        "share_id": pub["share_id"],
        "title": pub.get("title"),
        "status": lifecycle.visible_status(pub.get("status")),
        "head_version": pub.get("head_version"),
        "url": urls.get("url"),
        "share_url": urls.get("share_url"),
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
    from app.artifacts.knowledge import enabled as knowledge_enabled
    from app.artifacts.reader_auth import space_reader_enabled

    uid = human_id(user)
    stale = _stale_anchors(svc, pub, out["data"])
    out["data"] = [
        {
            **_with_urls(_with_mine(row, uid), pub, svc),
            **({"anchor_stale": stale[row["id"]]} if row["id"] in stale else {}),
        }
        for row in out["data"]
    ]
    out["page_passages"] = bool(knowledge_enabled() and space_reader_enabled())
    from src.artifacts.guests import guest_visibility

    out["guest_visibility"] = guest_visibility(pub)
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


@router.put(
    "/{artifact_id}/comments/{thread_id}/reactions",
    response_model=ArtifactCommentThread,
    response_model_exclude_unset=True,
)
def set_comment_reaction(
    request: Request,
    thread_id: str,
    body: ReactionSet,
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Set or take back your reaction (`up`, `down` or `heart`) on the thread's opening comment or one of its
    replies. Whoever may reply may react, never to their own comment (`403`). Answers the whole thread, each
    comment with its `reactions`. Only a person in their own browser session reacts: a personal access token, an
    agent, a chat credential or an admin's view-as get `403 interactive_session_required`."""
    from app.artifacts.reader_auth import interactive_self

    user, pub, level = ctx
    if interactive_self(request, user) is None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "interactive_session_required",
                "message": "a Reaction is a person's own signal: only that person in their own browser session can "
                "give it, never an agent or a token acting for them",
            },
        )
    try:
        thread = svc.react(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            thread_id=thread_id,
            comment_id=body.comment_id,
            reaction=body.reaction,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.comment.react",
        resource=pub["id"],
        params={
            "thread_id": thread_id,
            "comment_id": body.comment_id,
            "reaction": body.reaction,
        },
    )
    return _with_urls(_with_mine(thread, human_id(user)), pub, svc)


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


_IMAGE_BINARY = {
    f"image/{kind}": {"schema": {"type": "string", "format": "binary"}} for kind in ("png", "jpeg", "gif", "webp")
}


@router.post(
    "/{artifact_id}/comment-images",
    status_code=201,
    response_model=CommentImage,
    responses={200: {"model": CommentImage, "description": "You already uploaded the same image."}},
)
async def upload_comment_image(
    request: Request, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> JSONResponse:
    """Upload one image to attach to a comment or reply on this artifact.

    The body is the raw image sent as `application/octet-stream` (a type a cross-site form cannot send, which is
    what stands in for a CSRF token). The type is decided from the bytes: PNG, JPEG, GIF or WebP, anything else
    answers `415 not_an_image`; an image over `artifacts.limits.max_comment_image_bytes` (default 10 MiB) answers
    `413 image_too_large` while it streams. Whoever may comment on the artifact may upload, never an anonymous
    caller. Answers the `marker` to write into the comment as `![alt](agnes-asset:<sha256>)`; the image shows once
    the comment or reply is posted by the same person within a day, and only to people who can see that comment.
    `404 artifact_knowledge_spaces_disabled` while the `artifact_knowledge_spaces` switch is off.
    """
    from app.artifacts import comment_image_upload

    user, pub, level = ctx
    try:
        row, created, user_id = await comment_image_upload.receive(
            request, svc=svc, actor=_actor(user, level=level), artifact=pub
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    await asyncio.to_thread(
        log_safe,
        user_id=user_id,
        action="artifact.comment.image_upload",
        resource=pub["id"],
        params={"sha256": row["sha256"], "size": int(row["size"]), "deduplicated": not created},
    )
    return JSONResponse(comment_image_upload.body(row), status_code=201 if created else 200)


def _comment_image_row(svc: Any, user: Any, level: str, pub: dict, thread_id: str, sha256: str) -> dict | None:
    from src.artifacts import assets as asset_service
    from src.artifacts.asset_refs import assets_repo

    repo = assets_repo()
    if repo is None or not asset_service.switch_on():
        return None
    try:
        svc.get_comment(actor=_actor(user, level=level), artifact_id=pub["id"], thread_id=thread_id)
    except ArtifactError:
        return None
    row: dict | None = repo.comment_image(pub["id"], thread_id, sha256)
    return row


@router.get(
    "/{artifact_id}/comments/{thread_id}/images/{sha256}",
    response_model=None,
    response_class=Response,
    responses={
        200: {"description": "The image.", "content": _IMAGE_BINARY},
        206: {"description": "The requested byte range.", "content": _IMAGE_BINARY},
        404: {"description": "No such image in this thread, or the caller cannot see the thread."},
    },
)
async def comment_image(
    request: Request,
    thread_id: str,
    sha256: str = Path(pattern=r"^[0-9a-f]{64}$"),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> Response:
    """Stream an image attached to a comment thread to someone who can see that thread.

    Same visibility as `GET .../comments/{thread_id}`; the image must be linked to the thread or one of its
    replies. Every refusal is the same empty `404`. Served inline with the locked-down asset headers.
    """
    from app.artifacts import comment_image_upload

    user, pub, level = ctx
    row = await asyncio.to_thread(_comment_image_row, svc, user, level, pub, thread_id, sha256)
    return await comment_image_upload.respond(request, row)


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
