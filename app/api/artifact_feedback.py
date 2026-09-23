"""Artifact feedback + link resolution — main-origin REST API (wave 3).

Feedback is one long Markdown contribution to one version of an artifact —
not a version, not an anchored comment. A reader's assistant sends it; the
owner's assistant lists the open ones, incorporates them into a new version
and marks them addressed in it. Same prefix and gating shape as
``app/api/artifact_comments.py``: ``require_publication_level("read")`` is the
coarse gate (404 for an artifact the caller cannot see at all), and the
service decides the rest — who may submit (the comment predicate), who sees
what (owner/managers everything, anyone else their own), who may resolve.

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

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _service, _translate
from app.artifacts.access import effective_level, human_id, require_publication_level
from app.auth.dependencies import get_current_user
from src.artifacts.errors import PublicationError
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])

_require_read = require_publication_level("read")

#: Pydantic's own bound, a little above the service's 200 KB byte limit (a
#: character is at least one byte), so an absurd body is refused before it
#: is parsed while the precise UTF-8 byte check stays in the service.
_MAX_BODY_CHARS = 200 * 1024


class ArtifactFeedbackCreate(BaseModel):
    body: str = Field(max_length=_MAX_BODY_CHARS, description="The feedback, as Markdown (max 200 KB).")
    title: str | None = Field(default=None, max_length=200)
    version: int | None = Field(default=None, description="The version it is about; the head when omitted.")


class ArtifactFeedbackStatusUpdate(BaseModel):
    status: Literal["open", "addressed", "dismissed"]
    addressed_in_version: int | None = None
    note: str | None = Field(default=None, max_length=500)


def _with_mine(row: dict, user_id: str) -> dict:
    return {**row, "mine": row.get("author_user_id") == user_id}


@router.get("/by-share/{share_id}")
async def resolve_share_id(share_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """``{id, share_id, title, status, head_version, url}`` for the artifact
    a reader link points at — only when the caller may read it."""
    pub = svc.repo.get_by_share_id(share_id)
    if pub is None or effective_level(user, pub) is None:
        raise HTTPException(status_code=404, detail={"error": "publication_not_found"})
    return {
        "id": pub["id"],
        "share_id": pub["share_id"],
        "title": pub.get("title"),
        "status": pub.get("status"),
        "head_version": pub.get("head_version"),
        "url": svc.reader_urls(pub).get("url"),
    }


@router.post("/{publication_id}/feedback", status_code=201)
async def submit_feedback(
    body: ArtifactFeedbackCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        row = svc.submit_feedback(
            actor_or_guest=_actor(user, level=level),
            publication_id=pub["id"],
            body=body.body,
            title=body.title,
            version_number=body.version,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    # Says more than the middleware can: which feedback, which version and
    # how big — never the body or the title (content stays out of params).
    log_safe(
        user_id=human_id(user),
        action="artifact.feedback.submit",
        resource=pub["id"],
        params={
            "feedback_id": row["id"],
            "version": row["version_number"],
            "bytes": len(body.body.encode("utf-8")),
        },
    )
    return _with_mine(row, human_id(user))


@router.get("/{publication_id}/feedback")
async def list_feedback(
    status: Literal["open", "addressed", "dismissed"] | None = None,
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Owner/managers: every feedback plus ``counts``; anyone else: their own.
    ``may_submit`` tells a reader's client whether sending is open to them."""
    from app.artifacts.access import may_comment

    user, pub, level = ctx
    try:
        out = svc.list_feedback(actor_or_guest=_actor(user, level=level), publication_id=pub["id"], status=status)
    except PublicationError as exc:
        raise _translate(exc) from exc
    uid = human_id(user)
    out["data"] = [_with_mine(row, uid) for row in out["data"]]
    out["may_submit"] = may_comment(level, pub, is_guest=False) and pub["status"] not in ("final", "trashed")
    return out


@router.get("/{publication_id}/feedback/{feedback_id}")
async def get_feedback(feedback_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        row = svc.get_feedback(
            actor_or_guest=_actor(user, level=level), publication_id=pub["id"], feedback_id=feedback_id
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    return _with_mine(row, human_id(user))


@router.patch("/{publication_id}/feedback/{feedback_id}")
async def set_feedback_status(
    feedback_id: str, body: ArtifactFeedbackStatusUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Owner/managers: ``addressed`` (with ``addressed_in_version``),
    ``dismissed`` (optional ``note``) or back to ``open``. The author: only
    ``dismissed`` on their own OPEN feedback — a withdrawal."""
    user, pub, level = ctx
    try:
        row = svc.set_feedback_status(
            actor_or_guest=_actor(user, level=level),
            publication_id=pub["id"],
            feedback_id=feedback_id,
            status=body.status,
            addressed_in_version=body.addressed_in_version,
            note=body.note,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.feedback.status",
        resource=pub["id"],
        params={
            "feedback_id": feedback_id,
            "status": row["status"],
            "addressed_in_version": row.get("addressed_in_version"),
        },
    )
    return _with_mine(row, human_id(user))


__all__ = ["router"]
