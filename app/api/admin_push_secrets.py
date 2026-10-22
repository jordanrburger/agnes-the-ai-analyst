from __future__ import annotations

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.push.config import ENVIRONMENTS, SIGNING_KEY_VAULT_KEYS
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin", tags=["admin-push-secrets"])


class PushSecretBody(BaseModel):
    value: str


class PushSecretStatus(BaseModel):
    """One APNs signing key's presence for an environment. Never its value."""

    environment: str
    has_value: bool


class PushSecretsStatus(BaseModel):
    """What `GET /api/admin/push-secrets` answers."""

    secrets: list[PushSecretStatus]


def _vault_key(environment: str) -> str:
    if environment not in ENVIRONMENTS:
        raise HTTPException(status_code=400, detail="unknown_push_environment")
    return SIGNING_KEY_VAULT_KEYS[environment]


def _is_apns_signing_key(pem: str) -> bool:
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return False
    return isinstance(key, ec.EllipticCurvePrivateKey) and isinstance(key.curve, ec.SECP256R1)


@router.get("/push-secrets", response_model=PushSecretsStatus)
def list_push_secrets(admin: dict = Depends(require_admin)) -> PushSecretsStatus:
    """Presence of the APNs signing keys, one per environment. Never a value."""
    repo = system_secrets_repo()
    log_safe(user_id=admin["id"], action="push.secret.read", resource="push:secrets")
    return PushSecretsStatus(
        secrets=[
            PushSecretStatus(environment=env, has_value=bool(repo.has(SIGNING_KEY_VAULT_KEYS[env])))
            for env in ENVIRONMENTS
        ]
    )


@router.put("/push-secrets/{environment}", response_model=PushSecretStatus)
def set_push_secret(
    environment: str, body: PushSecretBody, admin: dict = Depends(require_super_admin)
) -> PushSecretStatus:
    """Store or rotate the APNs signing key (.p8 PEM) of one environment in the vault. Write-only; the next send uses it."""
    vault_key = _vault_key(environment)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    if not _is_apns_signing_key(value):
        raise HTTPException(status_code=400, detail="invalid_signing_key")
    try:
        system_secrets_repo().upsert(vault_key, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=admin["id"], action="push.secret.set", resource=f"push:{environment}")
    return PushSecretStatus(environment=environment, has_value=True)


@router.delete("/push-secrets/{environment}", status_code=204)
def delete_push_secret(environment: str, admin: dict = Depends(require_super_admin)) -> None:
    """Clear the APNs signing key of one environment from the vault. Devices registered for it stop receiving push notifications."""
    system_secrets_repo().delete(_vault_key(environment))
    log_safe(user_id=admin["id"], action="push.secret.clear", resource=f"push:{environment}")
