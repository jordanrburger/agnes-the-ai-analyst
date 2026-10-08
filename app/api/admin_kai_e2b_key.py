from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import kai_e2b_key
from app.auth.access import require_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/kai", tags=["admin-kai"])


class E2bKeyBody(BaseModel):
    value: str


class E2bKeyStatus(BaseModel):
    has_value: bool


@router.get("/e2b-key", response_model=E2bKeyStatus)
def get_e2b_key_status(user: dict = Depends(require_admin)) -> dict:
    log_safe(user_id=user.get("id"), action="kai.e2b_key.read", resource=kai_e2b_key.SECRET_NAME)
    return {"has_value": kai_e2b_key.has_value()}


@router.put("/e2b-key", status_code=204)
def set_e2b_key(body: E2bKeyBody, user: dict = Depends(require_admin)) -> None:
    if not body.value.strip():
        raise HTTPException(status_code=400, detail="value must not be empty")
    try:
        kai_e2b_key.store(body.value)
    except kai_e2b_key.InvalidE2bKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="kai.e2b_key.set", resource=kai_e2b_key.SECRET_NAME)


@router.delete("/e2b-key", status_code=204)
def clear_e2b_key(user: dict = Depends(require_admin)) -> None:
    kai_e2b_key.clear()
    log_safe(user_id=user["id"], action="kai.e2b_key.clear", resource=kai_e2b_key.SECRET_NAME)
