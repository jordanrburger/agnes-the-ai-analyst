from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import kai_e2b_key
from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, use_pg

router = APIRouter(prefix="/api/admin/kai", tags=["admin-kai"])


class E2bKeyBody(BaseModel):
    value: str


class E2bKeyStatus(BaseModel):
    has_value: bool
    domain: str


class E2bDomainBody(BaseModel):
    domain: str


@router.get("/e2b-key", response_model=E2bKeyStatus)
def get_e2b_key_status(user: dict = Depends(require_admin)) -> dict:
    log_safe(user_id=user.get("id"), action="kai.e2b_key.read", resource=kai_e2b_key.SECRET_NAME)
    return {"has_value": kai_e2b_key.has_value(), "domain": kai_e2b_key.displayed_domain()}


@router.put("/e2b-key", status_code=204)
def set_e2b_key(body: E2bKeyBody, user: dict = Depends(require_super_admin)) -> None:
    if not use_pg():
        raise RequiresPostgresBackend("Storing the Kai agent engine's E2B key")
    if not body.value.strip():
        raise HTTPException(status_code=400, detail="value must not be empty")
    try:
        kai_e2b_key.store(body.value)
    except kai_e2b_key.InvalidE2bKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="kai.e2b_key.set", resource=kai_e2b_key.SECRET_NAME)


@router.delete("/e2b-key", status_code=204)
def clear_e2b_key(user: dict = Depends(require_super_admin)) -> None:
    kai_e2b_key.clear()
    log_safe(user_id=user["id"], action="kai.e2b_key.clear", resource=kai_e2b_key.SECRET_NAME)


@router.put("/e2b-domain", status_code=204)
def set_e2b_domain(body: E2bDomainBody, user: dict = Depends(require_super_admin)) -> None:
    from app.api.admin import _diff_dicts, _load_current_instance_yaml, _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    if not use_pg():
        raise RequiresPostgresBackend("Setting the Kai agent engine's E2B domain")
    try:
        domain = kai_e2b_key.validate_domain(body.domain)
    except kai_e2b_key.InvalidE2bDomain as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _overlay_write_lock:
        reset_cache()
        before = _load_current_instance_yaml()
        _write_overlay_sections(config_path, {"kai": {"e2b_domain": domain}})
        reset_cache()
        after = _load_current_instance_yaml()
    diff = [row for row in _diff_dicts(before, after) if str(row.get("path", "")).startswith("kai.e2b_domain")]
    log_safe(
        user_id=user["id"],
        action="instance_config.update",
        resource="instance.yaml",
        params={"sections": ["kai"], "keys": ["kai.e2b_domain"], "diff": diff},
    )
