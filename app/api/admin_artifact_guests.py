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
    from src.artifacts.guests import invalidate_all_guest_sessions

    epoch = invalidate_all_guest_sessions(actor_user_id=str(user.get("id") or "") or None, reason="admin")
    return EndGuestSessionsResponse(epoch=epoch)


class RotateChallengeKeyResponse(BaseModel):
    rotated: bool


@router.post("/challenge-key/rotate", response_model=RotateChallengeKeyResponse)
def rotate_guest_challenge_key(user: dict = Depends(require_admin)) -> RotateChallengeKeyResponse:
    """Replace the secret that guest sign-in codes and links are checked with; every unused code and link stops working. The new value is never returned."""
    from src.artifacts.guests import rotate_challenge_key

    try:
        rotate_challenge_key(actor_user_id=str(user.get("id") or "") or None)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={"error": "vault_unavailable", "message": "the guest sign-in key could not be replaced; try again"},
        ) from exc
    return RotateChallengeKeyResponse(rotated=True)
