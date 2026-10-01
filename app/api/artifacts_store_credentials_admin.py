from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.instance_config import (
    ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME,
    ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME,
    artifacts_object_store_credential_source,
)
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/artifacts/store-credentials", tags=["artifacts"])

_RESOURCE = "artifacts/object_store_credentials"


class StoreCredentialsBody(BaseModel):
    access_key: str
    secret_key: str


class StoreCredentialsStatus(BaseModel):
    """Presence of the artifact store's key pair and which source is in use. Never a value."""

    access_key_set: bool
    secret_key_set: bool
    source: str


def _status() -> StoreCredentialsStatus:
    repo = system_secrets_repo()
    return StoreCredentialsStatus(
        access_key_set=repo.has(ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME),
        secret_key_set=repo.has(ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME),
        source=artifacts_object_store_credential_source(),
    )


@router.get("", response_model=StoreCredentialsStatus)
async def get_store_credentials(user: dict = Depends(require_admin)) -> StoreCredentialsStatus:
    """Whether the vault holds the artifact object store's access key and secret
    key, and which credential source the store uses now: `vault` (both rows
    set), `legacy_env` (the legacy `access_key_env`/`secret_key_env`
    indirection), `default_chain` (no key pair; the S3 client's own
    credential chain) or `invalid` (only one vault row set, or the vault is
    unreadable; the store refuses to start a client). Never returns a value."""
    status = _status()
    log_safe(user_id=user.get("id"), action="artifact.store_credentials.read", resource=_RESOURCE)
    return status


@router.put("", response_model=StoreCredentialsStatus)
async def set_store_credentials(
    body: StoreCredentialsBody, user: dict = Depends(require_admin)
) -> StoreCredentialsStatus:
    """Store (or rotate) the artifact object store's key pair in the vault.
    Write-only: both values are required, never echoed back and never
    audited. The vault pair wins over the legacy environment source and the
    next store call uses it, with no restart."""
    access_key = body.access_key.strip()
    secret_key = body.secret_key.strip()
    if not access_key or not secret_key:
        raise HTTPException(status_code=400, detail="access_key and secret_key are both required")
    repo = system_secrets_repo()
    try:
        repo.upsert(ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME, access_key)
        repo.upsert(ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME, secret_key)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="artifact.store_credentials.set", resource=_RESOURCE, params={})
    return _status()


@router.delete("", status_code=204)
async def clear_store_credentials(user: dict = Depends(require_admin)) -> None:
    """Drop both vault rows. The store falls back to the legacy environment
    source, or to the S3 client's own credential chain."""
    repo = system_secrets_repo()
    repo.delete(ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME)
    repo.delete(ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME)
    log_safe(user_id=user["id"], action="artifact.store_credentials.clear", resource=_RESOURCE, params={})
