from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo
from src.session_sensitivity.http_provider import PROVIDER_TOKEN_SECRET

router = APIRouter(prefix="/api/admin/session-analysis/sensitivity/provider-key", tags=["admin-session-analysis"])

RESOURCE = "session_analysis.sensitivity"


class SensitivityProviderKeyBody(BaseModel):
    value: str


class SensitivityProviderKeyStatus(BaseModel):
    """Whether the HTTP provider's bearer token is saved, and whether `session_analysis.sensitivity.provider` is
    `http`. Never the token itself."""

    set: bool
    configured: bool


def _switch_on() -> None:
    from app.switches import switch_value

    if not switch_value("session_sensitivity"):
        raise HTTPException(status_code=404, detail={"code": "session_sensitivity_disabled", "message": "Not found"})


def _configured() -> bool:
    from app.instance_config import get_value

    return str(get_value("session_analysis", "sensitivity", "provider", default="") or "").strip().lower() == "http"


def _vault_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "vault_key_invalid" if isinstance(exc, VaultKeyInvalidError) else "vault_key_not_configured",
            "hint": "The server's secrets key is missing or misconfigured, so the token can't be stored. "
            "Ask whoever runs the server to set AGNES_VAULT_KEY.",
        },
    )


@router.get("", response_model=SensitivityProviderKeyStatus)
def provider_key_status(admin: dict = Depends(require_admin)) -> SensitivityProviderKeyStatus:
    """Whether the sensitivity HTTP provider has its bearer token saved. Only while the session_sensitivity
    switch is on."""
    _switch_on()
    present = system_secrets_repo().has(PROVIDER_TOKEN_SECRET)
    log_safe(user_id=admin.get("id"), action="sensitivity.provider_key.read", resource=RESOURCE)
    return SensitivityProviderKeyStatus(set=present, configured=_configured())


@router.put("", status_code=204)
def set_provider_key(body: SensitivityProviderKeyBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store the bearer token the sensitivity HTTP provider is called with. The provider reads it on its next
    call. Only while the session_sensitivity switch is on."""
    _switch_on()
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no token provided")
    try:
        system_secrets_repo().upsert(PROVIDER_TOKEN_SECRET, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(
        user_id=admin.get("id"),
        action="sensitivity.provider_key.update",
        resource=RESOURCE,
        params={"changed": ["token"]},
    )


@router.delete("", status_code=204)
def remove_provider_key(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the HTTP provider's bearer token. Ratings through the HTTP provider fail until a token is set
    again. Only while the session_sensitivity switch is on."""
    _switch_on()
    system_secrets_repo().delete(PROVIDER_TOKEN_SECRET)
    log_safe(
        user_id=admin.get("id"),
        action="sensitivity.provider_key.update",
        resource=RESOURCE,
        params={"removed": ["token"]},
    )
