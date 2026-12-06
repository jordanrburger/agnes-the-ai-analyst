from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.decision_model import TOKEN_SECRET
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/decision-model/token", tags=["admin-decision-model"])

RESOURCE = "decision_model"


class DecisionModelTokenBody(BaseModel):
    value: str


class DecisionModelTokenStatus(BaseModel):
    """Whether the decision model's bearer token is saved and whether `decision_model.url` and `.model` are set.
    With `check`, the result of one test call. Never the token itself."""

    set: bool
    configured: bool
    check: dict[str, Any] | None = None


def _vault_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "vault_key_invalid" if isinstance(exc, VaultKeyInvalidError) else "vault_key_not_configured",
            "hint": "The server's secrets key is missing or misconfigured, so the token can't be stored. "
            "Ask whoever runs the server to set AGNES_VAULT_KEY.",
        },
    )


@router.get("", response_model=DecisionModelTokenStatus)
def decision_model_token_status(
    check: bool = Query(False, description="Also make one test call to the decision model"),
    admin: dict = Depends(require_admin),
) -> DecisionModelTokenStatus:
    """Whether the decision model's bearer token is saved and its address is set; with `check=true`, whether
    one test call answers."""
    from src.decision_model import check as run_check
    from src.decision_model import settings

    present = system_secrets_repo().has(TOKEN_SECRET)
    log_safe(user_id=admin.get("id"), action="decision_model.token.read", resource=RESOURCE)
    return DecisionModelTokenStatus(
        set=present, configured=settings() is not None, check=run_check() if check else None
    )


@router.put("", status_code=204)
def set_decision_model_token(body: DecisionModelTokenBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store the bearer token the decision model is called with. Read on its next call."""
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no token provided")
    try:
        system_secrets_repo().upsert(TOKEN_SECRET, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(
        user_id=admin.get("id"),
        action="decision_model.token.update",
        resource=RESOURCE,
        params={"changed": ["token"]},
    )


@router.delete("", status_code=204)
def remove_decision_model_token(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the decision model's bearer token. Calls fail until a token is set again."""
    system_secrets_repo().delete(TOKEN_SECRET)
    log_safe(
        user_id=admin.get("id"),
        action="decision_model.token.update",
        resource=RESOURCE,
        params={"removed": ["token"]},
    )
