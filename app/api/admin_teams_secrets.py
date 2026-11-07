from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.public_url import public_base_url
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from services.teams_bot.config import messaging_endpoint, teams_enabled, teams_settings
from services.teams_bot.secrets import SECRET_NAMES, VAULT_KEYS, teams_secret_status
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin", tags=["admin-teams-secrets"])


class TeamsSecretBody(BaseModel):
    value: str


class TeamsSecretStatus(BaseModel):
    """One Teams secret's presence. Never its value."""

    name: str
    source: str
    has_value: bool
    usable: bool


class TeamsSettingStatus(BaseModel):
    """Whether one Teams setting is filled in `instance.yaml`."""

    name: str
    source: str


class TeamsSecretsStatus(BaseModel):
    """What `GET /api/admin/teams-secrets` answers."""

    secrets: list[TeamsSecretStatus]
    settings: list[TeamsSettingStatus]
    app_type: str
    messaging_endpoint: str


def require_teams_bot_enabled() -> None:
    if not teams_enabled():
        raise HTTPException(status_code=404, detail={"kind": "teams_bot_disabled"})


def _require_known(name: str) -> str:
    if name not in SECRET_NAMES:
        raise HTTPException(status_code=400, detail="unknown_teams_secret")
    return VAULT_KEYS[name]


def _secret_row(name: str) -> TeamsSecretStatus:
    has_value, usable = teams_secret_status(name)
    return TeamsSecretStatus(name=name, source="vault" if has_value else "unset", has_value=has_value, usable=usable)


@router.get(
    "/teams-secrets",
    response_model=TeamsSecretsStatus,
)
def list_teams_secrets(request: Request, _admin: dict = Depends(require_admin)) -> TeamsSecretsStatus:
    """Presence of the Teams app password, which Teams settings are filled, and the messaging endpoint to give the Azure Bot. Never a value."""
    require_teams_bot_enabled()
    settings = teams_settings()
    return TeamsSecretsStatus(
        secrets=[_secret_row(name) for name in SECRET_NAMES],
        settings=[
            TeamsSettingStatus(name=key, source="config" if getattr(settings, key) else "unset")
            for key in ("app_id", "tenant_id")
        ],
        app_type=settings.app_type,
        messaging_endpoint=messaging_endpoint(public_base_url(request=request)),
    )


@router.put(
    "/teams-secrets/{name}",
    response_model=TeamsSecretStatus,
)
def set_teams_secret(
    name: str,
    body: TeamsSecretBody,
    _admin: dict = Depends(require_super_admin),
) -> TeamsSecretStatus:
    """Store or rotate the Teams app password in the vault. Write-only; the next request uses it."""
    require_teams_bot_enabled()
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
    return _secret_row(name)


@router.delete(
    "/teams-secrets/{name}",
    status_code=204,
)
def delete_teams_secret(name: str, _admin: dict = Depends(require_super_admin)) -> None:
    """Clear the Teams app password from the vault. The bot stops answering until a new one is stored."""
    require_teams_bot_enabled()
    system_secrets_repo().delete(_require_known(name))
