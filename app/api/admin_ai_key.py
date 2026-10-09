from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.secrets_vault import VaultKeyInvalidError
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/ai", tags=["admin"])

AI_KEY_ENV = "LLM_API_KEY"
AI_KEY_REFERENCE = "${" + AI_KEY_ENV + "}"


class AiKeyBody(BaseModel):
    value: str


class AiKeySaved(BaseModel):
    """Where the key went and what `ai.api_key` must say to use it."""

    env_var: str
    reference: str


def _persist(value: str | None) -> None:
    from app.instance_config import reset_cache
    from app.secrets import persist_overlay_token

    try:
        persist_overlay_token(AI_KEY_ENV, value)
    except VaultKeyInvalidError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "vault_key_invalid",
                "hint": "The server's secrets key is misconfigured, so the AI key can't be stored. "
                "Ask whoever runs the server to fix AGNES_VAULT_KEY.",
            },
        ) from exc
    reset_cache()


@router.put("/key", response_model=AiKeySaved)
async def set_ai_key(body: AiKeyBody, admin: dict = Depends(require_admin)) -> AiKeySaved:
    """Store the AI key as a secret (the vault when the server has one), never in the config
    file. Point `ai.api_key` at the returned `reference` so the AI features use it."""
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=422, detail="no key provided")
    _persist(value)
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"changed": ["api_key"]})
    return AiKeySaved(env_var=AI_KEY_ENV, reference=AI_KEY_REFERENCE)


@router.delete("/key", status_code=204)
async def remove_ai_key(admin: dict = Depends(require_admin)) -> None:
    """Remove the AI key saved from the admin page. A key the server has of its own takes over."""
    _persist(None)
    log_safe(user_id=admin.get("id"), action="ai.key.update", resource="ai", params={"removed": ["api_key"]})
