from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from app.api.data_apps import (
    REACHABLE_STATES,
    _feature_gate,
    _get_row_or_404,
    _reject_linked,
    _require_app_editor,
    release_op_lease,
    require_op_lease,
)
from app.auth.dependencies import get_current_user
from app.secrets_vault import VaultKeyNotConfiguredError, decrypt_secret, encrypt_secret
from src.audit_helpers import log_safe
from src.data_apps import secret_blob
from src.data_apps.runtime_settings import SettingsError, check_var_name
from src.repositories import data_apps_repo

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

_SHORTEST_VALUE_TO_MATCH = 6

_VAULT_KEY_MISSING = "vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets"


TokenOwner = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")
]


class SecretValueBody(BaseModel):
    value: str = Field(min_length=1)
    token_kind: Literal["service", "personal"] | None = Field(
        default=None,
        description="Whose token the value is: `service` (a team's or a technical account's) or `personal` (one person's). Recorded in the audit log only.",
    )
    token_owner: TokenOwner | None = Field(
        default=None,
        description="Who owns the token: the person, team or technical account. Recorded in the audit log only, never stored with the secret.",
    )


class DataAppSecretOut(BaseModel):
    name: str
    updated_at: str | None = None


class DataAppSecretsListOut(BaseModel):
    secrets: list[DataAppSecretOut]


class DataAppSecretSetOut(BaseModel):
    name: str
    updated_at: str
    redeploy_required: bool


class DataAppSecretUnsetOut(BaseModel):
    name: str
    removed: bool
    redeploy_required: bool


def _load(row: dict) -> tuple[dict[str, str], dict[str, str]]:
    enc = row.get("secrets_enc")
    if not enc:
        return {}, {}
    try:
        return secret_blob.load(decrypt_secret(enc.encode("ascii")))
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=_VAULT_KEY_MISSING) from exc
    except Exception as exc:
        raise HTTPException(status_code=409, detail="secrets_unreadable") from exc


def _store(row: dict, values: dict[str, str], updated: dict[str, str]) -> None:
    try:
        enc = encrypt_secret(secret_blob.dump(values, updated))
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(status_code=409, detail=_VAULT_KEY_MISSING) from exc
    data_apps_repo().update(row["id"], secrets_enc=enc.decode("ascii"))


def _validated_name(name: str) -> str:
    code = check_var_name(name, "secret")
    if code:
        raise HTTPException(status_code=422, detail=code)
    return name


def _authorised_row(slug: str, user: dict) -> dict:
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    _reject_linked(row)
    return row


@router.get("/{slug}/secrets", response_model=DataAppSecretsListOut)
async def list_data_app_secrets(slug: str, user: dict = Depends(get_current_user)):
    """Names of the secrets stored for an app, never their values — owner, Admin or collaborator."""
    row = _authorised_row(slug, user)
    values, updated = _load(row)
    log_safe(user_id=user["id"], action="data_app.secrets_list", resource=f"data_app:{slug}", params={})
    return {"secrets": [{"name": name, "updated_at": updated.get(name)} for name in sorted(values)]}


@router.put("/{slug}/secrets/{name}", response_model=DataAppSecretSetOut)
def set_data_app_secret(
    slug: str,
    name: str,
    payload: SecretValueBody,
    user: dict = Depends(get_current_user),
):
    """Set or rotate ONE secret, leaving the others untouched — owner, Admin or collaborator.

    The value is write-only: no endpoint ever returns it. A running app keeps
    the previous value until it is redeployed (``redeploy_required``).
    ``token_kind`` and ``token_owner`` say whose token the value is; the audit
    entry records them with the name and whether a stored value was replaced,
    never the value. ``422 token_owner_contains_secret`` when the owner field
    holds the value.
    """
    row = _authorised_row(slug, user)
    _validated_name(name)
    token = _token_params(payload)
    holder = require_op_lease(slug)
    try:
        row = data_apps_repo().get_by_slug(slug) or row
        values, updated = _load(row)
        try:
            secret_blob.check_value(payload.value)
            secret_blob.check_capacity(values, name)
        except SettingsError as exc:
            raise HTTPException(status_code=422, detail=exc.code) from exc
        rotated = name in values
        stamp = datetime.now(UTC).isoformat()
        values[name] = payload.value
        updated[name] = stamp
        _store(row, values, updated)
    finally:
        release_op_lease(slug, holder)
    log_safe(
        user_id=user["id"],
        action="data_app.secret_set",
        resource=f"data_app:{slug}",
        params={"name": name, "rotated": rotated, **token},
    )
    return {"name": name, "updated_at": stamp, "redeploy_required": row.get("state") in REACHABLE_STATES}


def _token_params(payload: SecretValueBody) -> dict[str, str]:
    owner = payload.token_owner
    if owner and len(payload.value) >= _SHORTEST_VALUE_TO_MATCH and payload.value in owner:
        raise HTTPException(status_code=422, detail="token_owner_contains_secret")
    params: dict[str, str] = {}
    if payload.token_kind:
        params["token_kind"] = payload.token_kind
    if owner:
        params["token_owner"] = owner
    return params


@router.delete("/{slug}/secrets/{name}", response_model=DataAppSecretUnsetOut)
def unset_data_app_secret(slug: str, name: str, user: dict = Depends(get_current_user)):
    """Remove ONE secret — owner, Admin or collaborator. A running app keeps it until redeployed."""
    row = _authorised_row(slug, user)
    holder = require_op_lease(slug)
    try:
        row = data_apps_repo().get_by_slug(slug) or row
        values, updated = _load(row)
        if name not in values:
            raise HTTPException(status_code=404, detail="secret_not_found")
        del values[name]
        updated.pop(name, None)
        _store(row, values, updated)
    finally:
        release_op_lease(slug, holder)
    log_safe(user_id=user["id"], action="data_app.secret_unset", resource=f"data_app:{slug}", params={"name": name})
    return {"name": name, "removed": True, "redeploy_required": row.get("state") in REACHABLE_STATES}
