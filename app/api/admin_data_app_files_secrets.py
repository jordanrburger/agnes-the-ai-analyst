from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.instance_config import data_apps_files_object_store_config
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.data_apps.files_store import CREDENTIAL_NAMES
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin", tags=["admin-data-app-files-secrets"])


class DataAppFilesSecretBody(BaseModel):
    value: str


class DataAppFilesSecretStatus(BaseModel):
    name: str
    has_value: bool


class DataAppFilesSecretsStatus(BaseModel):
    secrets: list[DataAppFilesSecretStatus]
    bucket_configured: bool


def _vault_name(name: str) -> str:
    vault_name = CREDENTIAL_NAMES.get(name)
    if vault_name is None:
        raise HTTPException(status_code=400, detail="unknown_data_app_files_secret")
    return vault_name


@router.get("/data-app-files-secrets", response_model=DataAppFilesSecretsStatus)
def list_data_app_files_secrets(user: dict = Depends(require_admin)) -> DataAppFilesSecretsStatus:
    repo = system_secrets_repo()
    secrets = [
        DataAppFilesSecretStatus(name=name, has_value=repo.has(vault_name))
        for name, vault_name in CREDENTIAL_NAMES.items()
    ]
    log_safe(user_id=user.get("id"), action="data_app_files.secret.read", resource="data_app_files_secrets")
    return DataAppFilesSecretsStatus(
        secrets=secrets, bucket_configured=data_apps_files_object_store_config() is not None
    )


@router.put("/data-app-files-secrets/{name}", status_code=204)
def set_data_app_files_secret(
    name: str,
    body: DataAppFilesSecretBody,
    user: dict = Depends(require_super_admin),
):
    vault_name = _vault_name(name)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        system_secrets_repo().upsert(vault_name, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(
        user_id=user["id"],
        action="data_app_files.secret.set",
        resource=f"data_app_files_secret:{name}",
        params={},
    )


@router.delete("/data-app-files-secrets/{name}", status_code=204)
def delete_data_app_files_secret(name: str, user: dict = Depends(require_super_admin)):
    vault_name = _vault_name(name)
    system_secrets_repo().delete(vault_name)
    log_safe(
        user_id=user["id"],
        action="data_app_files.secret.clear",
        resource=f"data_app_files_secret:{name}",
        params={},
    )
