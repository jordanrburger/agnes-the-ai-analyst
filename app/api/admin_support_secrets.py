"""Admin REST API for the support mirror's two shared secrets (vault-backed).

  - GET    /api/admin/support-secrets          presence/source status (no values)
  - PUT    /api/admin/support-secrets/{name}   set / rotate (write-only)
  - DELETE /api/admin/support-secrets/{name}   clear

Same contract as ``app/api/admin_slack_secrets.py``. All gated by
``require_admin``. The value lives only in the request body, then
Fernet-encrypted at rest in ``system_secrets`` (row ``support/intake_secret``
or ``support/push_secret``, :data:`support_config.VAULT_KEYS`); it is never
returned by any endpoint and never placed in an audit record (audit params
are empty).

The environment stays authoritative (``app/support_config.py``): a secret
reported as ``env`` resolves from the environment whatever the vault holds,
so a PUT for it is stored as staged and answered ``active: false`` until the
variable is removed, never reported as a rotation. The vault
row is read on every request, so a PUT or DELETE takes effect immediately,
with no restart.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import support_config
from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin", tags=["admin-support-secrets"])


class SupportSecretBody(BaseModel):
    value: str


class SupportSecretStatus(BaseModel):
    """One support secret's presence and source. Never its value."""

    name: str
    source: str
    has_value: bool
    usable: bool


class SupportInboundStatus(BaseModel):
    mode: str
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None


class SupportSecretsStatus(BaseModel):
    """What ``GET /api/admin/support-secrets`` answers."""

    secrets: list[SupportSecretStatus]
    min_length: int
    inbound: SupportInboundStatus


def _require_known(name: str) -> None:
    if name not in support_config.SECRET_NAMES:
        raise HTTPException(status_code=400, detail="unknown_support_secret")


@router.get("/support-secrets", response_model=SupportSecretsStatus)
async def list_support_secrets(user: dict = Depends(require_admin)) -> SupportSecretsStatus:
    """Presence/source status for the two support secrets. Never a value.

    ``usable`` is whether the resolved value clears the length floor: an
    environment value shorter than it reports ``source: env`` and
    ``usable: false``, which is the state an operator otherwise cannot see.
    A vault row that cannot be decrypted reports ``source: vault``,
    ``usable: false``.
    """
    out = []
    for name in support_config.SECRET_NAMES:
        source, usable = support_config.secret_status(name)
        out.append(SupportSecretStatus(name=name, source=source, has_value=source != "unset", usable=usable))
    # NEVER a value: this endpoint only ever reports presence/source.
    log_safe(user_id=user.get("id"), action="support.secret.read", resource="support_secrets")
    return SupportSecretsStatus(
        secrets=out,
        min_length=support_config.MIN_SECRET_LENGTH,
        inbound=SupportInboundStatus(**support_config.inbound_status()),
    )


class SupportSecretWriteResult(BaseModel):
    """What a PUT answers: whether the stored value is the one now in use."""

    name: str
    active: bool
    source: str
    detail: str


@router.put("/support-secrets/{name}", response_model=SupportSecretWriteResult)
async def set_support_secret(
    name: str,
    body: SupportSecretBody,
    user: dict = Depends(require_super_admin),
) -> SupportSecretWriteResult:
    """Store (or rotate) the vault secret for ``name``. Write-only.

    The value is stripped, as the resolver strips it, and refused under
    :data:`support_config.MIN_SECRET_LENGTH`: stored, it would read as unset
    and switch the feature off without a word, which is worse than a 400.

    Under an environment override the value is still stored, so an operator
    can stage it before removing the variable and the mirror never goes
    without a credential in between. The answer says so: ``active: false``,
    ``source: env``. Storing is not a rotation until that variable is gone.
    """
    _require_known(name)
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="secret value required")
    if len(value) < support_config.MIN_SECRET_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=(
                f"secret_too_short: {name} must be at least {support_config.MIN_SECRET_LENGTH} "
                "characters, or it is treated as unset. Generate one with: "
                "python -c 'import secrets; print(secrets.token_urlsafe(32))'"
            ),
        )
    try:
        system_secrets_repo().upsert(support_config.VAULT_KEYS[name], value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    # Params intentionally empty: the value never enters the audit record.
    log_safe(user_id=user["id"], action="support.secret.set", resource=f"support_secret:{name}", params={})
    # Ask the resolver rather than re-deriving env > vault here.
    source, _ = support_config.secret_status(name)
    if source != "vault":
        return SupportSecretWriteResult(
            name=name,
            active=False,
            source=source,
            detail=(
                f"env_override: stored in the vault, but {name} is set in the server environment, which "
                "always wins. The stored value takes effect once that variable is removed."
            ),
        )
    return SupportSecretWriteResult(name=name, active=True, source="vault", detail="the next request uses it")


@router.delete("/support-secrets/{name}", status_code=204)
async def delete_support_secret(
    name: str,
    user: dict = Depends(require_super_admin),
):
    """Drop the vault row for ``name``. Resolution falls back to env / unset."""
    _require_known(name)
    system_secrets_repo().delete(support_config.VAULT_KEYS[name])
    log_safe(user_id=user["id"], action="support.secret.clear", resource=f"support_secret:{name}", params={})
