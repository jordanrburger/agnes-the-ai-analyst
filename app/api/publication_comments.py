"""Publication comment threads — main-origin REST API (spec §11, §13).

Split out of ``app/api/publications.py`` purely for file size; same prefix
(``/api/publications/{publication_id}/comments...``), same gating
(``require_publication_level("read")`` plus the service's own per-row "own
thread" rules — ``open_thread``/``reply``/``resolve``/``delete_thread``
already enforce ``may_comment`` and thread ownership, so the route itself
only needs the coarse read gate).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.publications import _actor, _service, _translate
from app.publications.access import human_id, require_publication_level
from src.audit_helpers import log_safe
from src.publications.errors import PublicationError

router = APIRouter(prefix="/api/publications", tags=["publications"])

_require_read = require_publication_level("read")


class ThreadCreate(BaseModel):
    version: int
    selector: dict
    body: str = Field(max_length=8000)


class ReplyCreate(BaseModel):
    body: str = Field(max_length=8000)


class ResolveBody(BaseModel):
    resolved: bool = True


@router.get("/{publication_id}/comments")
async def list_comments(
    version: int | None = None, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    _user, pub, _level = ctx
    threads = svc.comments.list_threads(pub["id"], version_number=version)
    return {"data": threads}


@router.post("/{publication_id}/comments", status_code=201)
async def create_thread(body: ThreadCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        thread = svc.open_thread(
            actor_or_guest=_actor(user, level=level),
            publication_id=pub["id"],
            version_number=body.version,
            selector=body.selector,
            body=body.body,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.comment.create",
        resource=pub["id"],
        params={"thread_id": thread["id"], "version": body.version},
    )
    return thread


@router.post("/{publication_id}/comments/{thread_id}/replies", status_code=201)
async def reply_to_thread(
    thread_id: str, body: ReplyCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        reply = svc.reply(
            actor_or_guest=_actor(user, level=level), publication_id=pub["id"], thread_id=thread_id, body=body.body
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user), action="publication.comment.reply", resource=pub["id"], params={"thread_id": thread_id}
    )
    return reply


@router.post("/{publication_id}/comments/{thread_id}/resolve")
async def resolve_thread(
    thread_id: str, body: ResolveBody, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        thread = svc.resolve(
            actor_or_guest=_actor(user, level=level),
            publication_id=pub["id"],
            thread_id=thread_id,
            resolved=body.resolved,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.comment.resolve",
        resource=pub["id"],
        params={"thread_id": thread_id, "resolved": body.resolved},
    )
    return thread


@router.delete("/{publication_id}/comments/{thread_id}", status_code=204)
async def delete_thread(thread_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.delete_thread(actor_or_guest=_actor(user, level=level), publication_id=pub["id"], thread_id=thread_id)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user), action="publication.comment.delete", resource=pub["id"], params={"thread_id": thread_id}
    )


__all__ = ["router"]
