from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin

router = APIRouter(prefix="/api/admin/artifact-guests", tags=["admin"])


class EndGuestSessionsResponse(BaseModel):
    epoch: int


@router.post("/end-sessions", response_model=EndGuestSessionsResponse)
def end_guest_sessions(user: dict = Depends(require_admin)) -> EndGuestSessionsResponse:
    """End every artifact guest session and every unused guest sign-in code on this instance at once."""
    from app.switches import switch_value
    from src.artifacts.guests import ROLLOUT_SWITCH, invalidate_all_guest_sessions

    if not switch_value(ROLLOUT_SWITCH):
        raise HTTPException(status_code=404, detail={"error": "artifact_guests_disabled"})
    epoch = invalidate_all_guest_sessions(actor_user_id=str(user.get("id") or "") or None, reason="admin")
    return EndGuestSessionsResponse(epoch=epoch)
