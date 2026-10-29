from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.repositories import system_secrets_repo
from src.voice.config import SECRET_NAMES, VAULT_KEYS

router = APIRouter(prefix="/api/admin", tags=["admin-voice-secrets"])


class VoiceSecretBody(BaseModel):
    value: str


class VoiceSecretStatus(BaseModel):
    """One voice secret's presence. Never its value."""

    name: str
    has_value: bool


class VoiceSecretsStatus(BaseModel):
    """What `GET /api/admin/voice-secrets` answers."""

    secrets: list[VoiceSecretStatus]


def _require_known(name: str) -> str:
    if name not in SECRET_NAMES:
        raise HTTPException(status_code=400, detail="unknown_voice_secret")
    return VAULT_KEYS[name]


@router.get("/voice-secrets", response_model=VoiceSecretsStatus)
async def list_voice_secrets(_admin: dict = Depends(require_admin)) -> VoiceSecretsStatus:
    """Presence of the voice-call secrets (Gemini API key, Twilio account SID and auth token). Never a value."""
    repo = system_secrets_repo()
    return VoiceSecretsStatus(
        secrets=[VoiceSecretStatus(name=name, has_value=bool(repo.has(VAULT_KEYS[name]))) for name in SECRET_NAMES]
    )


@router.put("/voice-secrets/{name}", response_model=VoiceSecretStatus)
async def set_voice_secret(
    name: str,
    body: VoiceSecretBody,
    _admin: dict = Depends(require_super_admin),
) -> VoiceSecretStatus:
    """Store or rotate one voice-call secret in the vault. Write-only; the next call uses it."""
    vault_key = _require_known(name)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        system_secrets_repo().upsert(vault_key, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    return VoiceSecretStatus(name=name, has_value=True)


@router.delete("/voice-secrets/{name}", status_code=204)
def delete_voice_secret(name: str, _admin: dict = Depends(require_super_admin)) -> None:
    """Clear one voice-call secret from the vault. Calls that need it answer `voice_not_configured`."""
    system_secrets_repo().delete(_require_known(name))
