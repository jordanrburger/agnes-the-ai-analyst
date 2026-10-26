from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/ai", tags=["admin"])

AI_KEY_SECRET = "ai/api_key"


class AiKeyBody(BaseModel):
    value: str


class AiKeyStatus(BaseModel):
    """Whether an AI key is saved from the admin page. Never the key itself."""

    set: bool


def _vault_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "vault_key_invalid" if isinstance(exc, VaultKeyInvalidError) else "vault_key_not_configured",
            "hint": "The server's secrets key is missing or misconfigured, so the AI key can't be stored. "
            "Ask whoever runs the server to set AGNES_VAULT_KEY.",
        },
    )


@router.get("/key", response_model=AiKeyStatus)
async def ai_key_status(admin: dict = Depends(require_admin)) -> AiKeyStatus:
    """Whether the AI features have a key saved from the admin page."""
    present = system_secrets_repo().has(AI_KEY_SECRET)
    log_safe(user_id=admin.get("id"), action="ai.key.read", resource="ai")
    return AiKeyStatus(set=present)


@router.put("/key", status_code=204)
def set_ai_key(body: AiKeyBody, admin: dict = Depends(require_super_admin)) -> None:
    """Store the AI key in the secrets vault. The AI features use it on their next call, ahead of
    any `ai.api_key` in the configuration."""
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no key provided")
    try:
        system_secrets_repo().upsert(AI_KEY_SECRET, value)
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise _vault_unavailable(exc) from exc
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"changed": ["api_key"]})


@router.delete("/key", status_code=204)
def remove_ai_key(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the AI key saved from the admin page. The `ai.api_key` in the configuration, if any,
    takes over."""
    system_secrets_repo().delete(AI_KEY_SECRET)
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"removed": ["api_key"]})
