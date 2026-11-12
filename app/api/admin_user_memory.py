from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.repositories import memory_notes_repo, users_repo

router = APIRouter(prefix="/api/admin/users", tags=["admin-user-memory"])


class UserMemorySummary(BaseModel):
    """How much personal memory one person has: counts only, never the text."""

    user_id: str
    active: int
    waiting: int
    retired: int
    last_write: str | None = None


def _known_user(user_id: str) -> None:
    if users_repo().get_by_id(user_id) is None:
        raise HTTPException(status_code=404, detail={"code": "user_not_found", "message": "User not found"})


@router.get("/{user_id}/memory/summary", response_model=UserMemorySummary)
def user_memory_summary(user_id: str, admin: dict = Depends(require_admin)) -> UserMemorySummary:
    """Counts of one person's own Memory Notes and the notes their runs wrote in agents: active, waiting for them, removed, and the last write. The text of a note is never returned."""
    _known_user(user_id)
    summary = memory_notes_repo().summary_for_user(user_id)
    log_safe(
        user_id=str(admin["id"]),
        action="memory.user_summary_read",
        resource=f"user:{user_id}",
        params={},
        result="success",
    )
    return UserMemorySummary(user_id=user_id, **summary)


@router.delete("/{user_id}/memory", status_code=204)
def erase_user_memory(user_id: str, admin: dict = Depends(require_admin)) -> Response:
    """Erase one person's personal memory for good: their own notes, the notes their runs wrote in agents, and their captured and declined notes. Their memory setting stays as they chose it, and notes an agent's owner shared stay with that agent."""
    _known_user(user_id)
    erased = memory_notes_repo().erase_user(user_id)
    log_safe(
        user_id=str(admin["id"]),
        action="memory.user_erase",
        resource=f"user:{user_id}",
        params=erased,
        result="success",
    )
    return Response(status_code=204)
