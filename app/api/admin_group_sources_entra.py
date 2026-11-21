from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.admin_group_sources import ADMIN_GROUP_HINTS, AdminGroupReport, _repo, _write, admin_group_report
from app.api.directory_sync_report import SYNC_REPORT_DESCRIPTION, SyncReport, load_sync_report
from app.auth.access import require_admin
from app.auth.group_sources import entra, entra_config
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.super_admin import require_super_admin
from app.cursor import MAX_OFFSET
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/group-sources/entra", tags=["admin-group-sources"])

RESOURCE = "group_source:entra"
PERMISSIONS = ("User.Read.All", "GroupMember.Read.All")

_HINTS = {
    "not_configured": "Enter the directory (tenant) ID and the application (client) ID, and store the client secret first.",
    "client_rejected": "Entra rejected the client. Check the application (client) ID and the client secret.",
    "client_not_found": "No app registration with this application (client) ID exists in the tenant.",
    "secret_expired": "The client secret has expired. Create a new one on the app registration and store it here.",
    "tenant_not_found": "No tenant with this directory (tenant) ID exists.",
    "token_rejected": "Entra did not issue a token. Check the tenant ID, the client ID and the client secret.",
    "unauthorized": "Microsoft Graph rejected the token. Check the client ID and the client secret.",
    "permission_missing": "Grant the application permissions User.Read.All and GroupMember.Read.All on the app registration and give admin consent.",
    "rate_limited": "Microsoft Graph is rate limiting requests. Try again in a minute.",
    "server_error": "Microsoft Graph answered with a server error. Try again later.",
    "network": "Microsoft Graph could not be reached from this server.",
    "bad_response": "Microsoft Graph answered in an unexpected format.",
    "too_many_groups": "The user is in more groups than can be read. Remove the user from some groups in Entra.",
    "user_not_found": "No Entra user has this address as user principal name or mail.",
    "ambiguous_login": "More than one Entra user has this address.",
    "account_disabled": "The Entra account is disabled.",
}


class EntraConfigBody(BaseModel):
    tenant_id: str
    client_id: str
    group_prefix: str = ""
    admin_group: str | None = None


class EntraSecretBody(BaseModel):
    value: str


class EntraTestBody(BaseModel):
    login: str | None = None


class EntraSourceStatus(BaseModel):
    enabled: bool
    tenant_id: str
    client_id: str
    group_prefix: str
    admin_group: str
    secret_present: bool
    vault_ready: bool
    bound_users: int
    conflicts: int
    per_user_problems: int
    not_eligible_users: int
    entra_memberships: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_failure_outcome: str | None
    it_request: str
    sync_report: SyncReport = Field(description=SYNC_REPORT_DESCRIPTION)


class EntraTestGroup(BaseModel):
    id: str
    name: str
    mirrored: bool


class EntraTestResult(BaseModel):
    ok: bool
    enabled: bool
    error_code: str
    hint: str
    entra_user_id: str
    login: str
    groups: list[EntraTestGroup]
    admin_group: AdminGroupReport | None = None


class EntraStateBody(BaseModel):
    enabled: bool


class EntraStateResult(BaseModel):
    enabled: bool
    removed_memberships: int
    test: EntraTestResult | None


class EntraBinding(BaseModel):
    user_id: str
    email: str
    external_id: str | None
    login_at_link: str | None
    last_outcome: str | None
    attempted_at: datetime | None
    synced_at: datetime | None


class EntraBindings(BaseModel):
    bindings: list[EntraBinding]


def _it_request(cfg: entra_config.EntraConfig) -> str:
    return (
        "Entra app registration for reading group memberships\n"
        "1. Entra admin center > App registrations > New registration (any name, no redirect URI).\n"
        "2. Certificates & secrets: create a client secret and send it back with the Directory (tenant) ID "
        "and the Application (client) ID from the Overview page.\n"
        "3. API permissions > Add a permission > Microsoft Graph > Application permissions: "
        f"{' and '.join(PERMISSIONS)}.\n"
        "4. Grant admin consent for the tenant on the same page.\n"
        + (f"Tenant on file: {cfg.tenant_id}\n" if cfg.tenant_id else "")
    )


def _status() -> EntraSourceStatus:
    from app.secrets_vault import can_store_secrets

    repo = _repo()
    stats = repo.stats(entra.SOURCE)
    cfg = entra_config.load()
    return EntraSourceStatus(
        enabled=cfg.enabled,
        tenant_id=cfg.tenant_id,
        client_id=cfg.client_id,
        group_prefix=cfg.group_prefix,
        admin_group=cfg.admin_group,
        secret_present=entra_config.client_secret_present(),
        vault_ready=can_store_secrets(),
        it_request=_it_request(cfg),
        entra_memberships=repo.membership_count(entra.SOURCE),
        sync_report=load_sync_report("entra"),
        **stats,
    )


def _save(values: dict[str, Any]) -> None:
    _write(values, source="entra")


def _probe_result(result: entra.ProbeResult, *, enabled: bool) -> EntraTestResult:
    return EntraTestResult(
        ok=result.ok,
        enabled=enabled,
        error_code=result.error_code,
        hint=_HINTS.get(result.error_code, ""),
        entra_user_id=result.entra_user_id,
        login=result.login,
        groups=[EntraTestGroup(id=g.id, name=g.name, mirrored=g.mirrored) for g in result.groups],
        admin_group=admin_group_report(result.admin_group, ADMIN_GROUP_HINTS),
    )


@router.get("", response_model=EntraSourceStatus)
def get_entra_source(user: dict = Depends(require_admin)) -> EntraSourceStatus:
    """Settings, secret presence and health of the Microsoft Entra ID group source, and `sync_report`: `groups` and `people`, each saying in words what works and what does not (`state`, `summary`) and, for a missing permission, which one to grant, where and what does not work until then; `people` is `off` while directory sync is off. Never returns the client secret."""
    status = _status()
    log_safe(user_id=user.get("id"), action="group_source.read", resource=RESOURCE)
    return status


@router.put("/config", response_model=EntraSourceStatus)
def put_entra_config(body: EntraConfigBody, user: dict = Depends(require_super_admin)) -> EntraSourceStatus:
    """Save the directory (tenant) ID, application (client) ID, optional group prefix and optional admin group. Changing the tenant or client ID turns the source off. `admin_group` is an Entra group object ID (a GUID): its members, nested groups included, get the Admin role (a membership the source writes and removes with the group's); changing it does not turn the source off and takes effect at each person's next refresh. An omitted `admin_group` stays as it is; an empty one clears it."""
    _repo()
    tenant_id = body.tenant_id.strip().lower()
    client_id = body.client_id.strip().lower()
    group_prefix = body.group_prefix.strip()
    for field, problem in (
        ("tenant_id", entra_config.tenant_id_error(tenant_id)),
        ("client_id", entra_config.client_id_error(client_id) if client_id else None),
        ("group_prefix", entra_config.prefix_error(group_prefix)),
    ):
        if problem:
            raise HTTPException(status_code=422, detail=f"{field}: {problem}")
    current = entra_config.load()
    values: dict[str, Any] = {"tenant_id": tenant_id, "client_id": client_id, "group_prefix": group_prefix}
    if body.admin_group is not None:
        admin_group = body.admin_group.strip().lower()
        problem = entra_config.admin_group_error(admin_group)
        if problem:
            raise HTTPException(status_code=422, detail=f"admin_group: {problem}")
        values["admin_group"] = admin_group
    if (tenant_id, client_id) != (current.tenant_id, current.client_id):
        values["enabled"] = False
        entra.reset_clients()
    _save(values)
    log_safe(
        user_id=user["id"],
        action="group_source.config_update",
        resource=RESOURCE,
        params={
            "tenant_id": tenant_id,
            "client_id": client_id,
            "group_prefix": group_prefix,
            "admin_group": values.get("admin_group", current.admin_group),
        },
    )
    return _status()


@router.put("/client-secret", status_code=204)
def set_entra_client_secret(body: EntraSecretBody, user: dict = Depends(require_super_admin)) -> None:
    """Store or rotate the client secret of the app registration. Write-only; the value is never returned."""
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    _repo()
    if not body.value.strip():
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        system_secrets_repo().upsert(entra_config.VAULT_KEY, body.value.strip())
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    entra.reset_clients()
    log_safe(user_id=user["id"], action="group_source.secret_set", resource=RESOURCE)


@router.delete("/client-secret", status_code=204)
def clear_entra_client_secret(user: dict = Depends(require_super_admin)) -> None:
    """Remove the stored client secret and turn the source off. Memberships, groups and bindings stay until the source is turned off with `PUT /state`."""
    from src.repositories import system_secrets_repo

    _repo()
    system_secrets_repo().delete(entra_config.VAULT_KEY)
    _save({"enabled": False})
    entra.reset_clients()
    log_safe(user_id=user["id"], action="group_source.secret_clear", resource=RESOURCE)


@router.post("/test", response_model=EntraTestResult)
@_rate_limiter.limit("20/hour")
def test_entra_source(request: Request, body: EntraTestBody, user: dict = Depends(require_admin)) -> EntraTestResult:
    """Look one address up in Entra and list the groups it is a transitive member of. Writes nothing."""
    _repo()
    login = (body.login or user["email"]).strip()
    result = entra.probe(login)
    log_safe(
        user_id=user["id"],
        action="group_source.test",
        resource=RESOURCE,
        params={"login": login, "ok": result.ok, "error_code": result.error_code, "groups": len(result.groups)},
    )
    return _probe_result(result, enabled=entra_config.load().enabled)


def _turn_on(user: dict) -> EntraStateResult:
    result = entra.probe(user["email"])
    if result.ok:
        _save({"enabled": True})
    log_safe(
        user_id=user["id"],
        action="group_source.enable",
        resource=RESOURCE,
        params={"ok": result.ok, "error_code": result.error_code},
        result="success" if result.ok else "error:test_failed",
    )
    enabled = entra_config.load().enabled
    return EntraStateResult(enabled=enabled, removed_memberships=0, test=_probe_result(result, enabled=enabled))


def _turn_off(user: dict) -> EntraStateResult:
    repo = _repo()
    _save({"enabled": False})
    removed = repo.purge_source(entra.SOURCE)
    log_safe(
        user_id=user["id"],
        action="group_source.disable",
        resource=RESOURCE,
        params={"removed_memberships": removed},
    )
    return EntraStateResult(enabled=False, removed_memberships=removed, test=None)


@router.put("/state", response_model=EntraStateResult)
@_rate_limiter.limit("20/hour")
def set_entra_source_state(
    request: Request, body: EntraStateBody, user: dict = Depends(require_super_admin)
) -> EntraStateResult:
    """Turn the source on or off. On runs the test for the caller's own address and enables only if it passes; off removes every Entra membership, including those a Microsoft sign-in wrote, while groups and their grants stay."""
    _repo()
    return _turn_on(user) if body.enabled else _turn_off(user)


@router.get("/bindings", response_model=EntraBindings)
def list_entra_bindings(
    only_conflicts: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(require_admin),
) -> EntraBindings:
    """Accounts bound to an Entra user, or only those in conflict."""
    rows = _repo().list_bindings(entra.SOURCE, only_conflicts=only_conflicts, limit=limit, offset=offset)
    log_safe(
        user_id=user.get("id"),
        action="group_source.bindings_read",
        resource=RESOURCE,
        params={"only_conflicts": only_conflicts, "count": len(rows)},
    )
    return EntraBindings(bindings=[EntraBinding(**row) for row in rows])


@router.delete("/bindings/{user_id}", status_code=204)
def unlink_entra_binding(user_id: str, user: dict = Depends(require_super_admin)) -> None:
    """Forget an account's Entra binding and remove its Entra memberships; the next refresh or Microsoft sign-in binds it again."""
    if not _repo().unlink(user_id, entra.SOURCE):
        raise HTTPException(status_code=404, detail="binding_not_found")
    log_safe(user_id=user["id"], action="group_source.binding_unlink", resource=f"{RESOURCE}:{user_id}")
