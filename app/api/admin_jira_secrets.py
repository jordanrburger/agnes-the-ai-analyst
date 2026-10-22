from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from connectors.jira import config as jira_config
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin", tags=["admin-jira-secrets"])


class JiraSecretBody(BaseModel):
    value: str


class JiraSecretStatus(BaseModel):
    name: str
    source: str
    has_value: bool
    usable: bool


class JiraSettingStatus(BaseModel):
    name: str
    source: str


class JiraSecretsStatus(BaseModel):
    secrets: list[JiraSecretStatus]
    settings: list[JiraSettingStatus]


def _require_known(name: str) -> None:
    if name not in jira_config.SECRET_NAMES:
        raise HTTPException(status_code=400, detail="unknown_jira_secret")


@router.get("/jira-secrets", response_model=JiraSecretsStatus)
def list_jira_secrets(user: dict = Depends(require_admin)) -> JiraSecretsStatus:
    secrets = []
    for name in jira_config.SECRET_NAMES:
        source, usable = jira_config.secret_status(name)
        secrets.append(JiraSecretStatus(name=name, source=source, has_value=source != "unset", usable=usable))
    settings = [
        JiraSettingStatus(name=key, source=jira_config.resolve_setting(key)[1]) for key in jira_config.SETTING_ENV_NAMES
    ]
    log_safe(user_id=user.get("id"), action="jira.secret.read", resource="jira_secrets")
    return JiraSecretsStatus(secrets=secrets, settings=settings)


@router.put("/jira-secrets/{name}", status_code=204)
def set_jira_secret(name: str, body: JiraSecretBody, user: dict = Depends(require_super_admin)) -> None:
    _require_known(name)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        system_secrets_repo().upsert(jira_config.VAULT_KEYS[name], value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="jira.secret.set", resource=f"jira_secret:{name}", params={})


@router.delete("/jira-secrets/{name}", status_code=204)
def delete_jira_secret(name: str, user: dict = Depends(require_super_admin)) -> None:
    _require_known(name)
    system_secrets_repo().delete(jira_config.VAULT_KEYS[name])
    log_safe(user_id=user["id"], action="jira.secret.clear", resource=f"jira_secret:{name}", params={})
