from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.dependencies import get_current_user
from services.teams_bot import binding
from services.teams_bot.config import teams_enabled

router = APIRouter(prefix="/api/teams", tags=["teams"])


class TeamsBindPreview(BaseModel):
    """The Teams account a binding link would link to the signed-in Agnes account."""

    display_name: str | None


class TeamsBindBody(BaseModel):
    code: str


class TeamsBindResult(BaseModel):
    """The Teams account now linked to the signed-in Agnes account."""

    ok: bool
    display_name: str | None


def _require_enabled() -> None:
    if not teams_enabled():
        raise HTTPException(status_code=404, detail={"kind": "teams_bot_disabled"})


@router.get("/bind", response_model=TeamsBindPreview)
def preview_teams_bind(
    code: str = Query(..., max_length=128), user: dict = Depends(get_current_user)
) -> TeamsBindPreview:
    """Show which Teams account a binding link from the Teams bot would link, without linking it."""
    _require_enabled()
    account = binding.peek_code(code)
    if account is None:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    return TeamsBindPreview(display_name=account.display_name)


@router.post("/bind", response_model=TeamsBindResult, status_code=201)
def bind_teams(body: TeamsBindBody, user: dict = Depends(get_current_user)) -> TeamsBindResult:
    """Link the Teams account that asked for this binding link to the signed-in Agnes account."""
    _require_enabled()
    if len(body.code) > 128:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    account = binding.redeem_code(body.code, user["id"])
    if account is None:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    return TeamsBindResult(ok=True, display_name=account.display_name)
