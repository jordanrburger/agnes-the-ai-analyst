from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.directory_sync_report import SYNC_REPORT_DESCRIPTION, SyncReport, load_sync_report
from app.auth.access import require_admin
from app.auth.group_sources import okta, okta_config, okta_keys
from app.auth.group_sources.types import AdminGroupReport as DirectoryAdminGroupReport
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.super_admin import require_super_admin
from app.cursor import MAX_OFFSET
from app.instance_config import get_instance_brand_short, with_brand
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/admin/group-sources/okta", tags=["admin-group-sources"])

RESOURCE = "group_source:okta"

ADMIN_GROUP_HINTS = {
    "admin_group_not_read": "This group is not among the groups {brand} reads, so nobody gets Admin from it. In group mode it must start with the group prefix or be listed in the group IDs.",
    "admin_group_skipped": "The group prefix skips this group, so nobody gets Admin from it. Change the prefix so it matches the group.",
}

_HINTS = {
    "not_configured": "Enter the Okta domain and client ID, and generate a key first.",
    "client_rejected": "Okta rejected the client. Check the client ID and that the public key shown here is the one saved on the Okta app.",
    "scope_not_granted": "Grant the okta.users.read scope on the app's Okta API Scopes tab.",
    "role_missing": "Assign the Read-only Administrator role on the app's Admin roles tab.",
    "dpop_rejected": "Okta rejected the proof-of-possession header. Check the server clock.",
    "unauthorized": "Okta rejected the request. Check the client ID and the public key.",
    "rate_limited": "Okta is rate limiting requests. Try again in a minute.",
    "server_error": "Okta answered with a server error. Try again later.",
    "network": "The Okta domain could not be reached from this server.",
    "bad_response": "Okta answered in an unexpected format.",
    "too_many_groups": "The user is in more groups than can be read. Remove the user from some groups in Okta.",
    "user_not_found": "No Okta user has this login. The Okta login must equal the account's email.",
    "ambiguous_login": "More than one Okta user has this login.",
    "group_forbidden": "Okta refused to list this group's members. Ask the Okta admin to add the group to the app's allowed groups.",
    "group_listing_forbidden": "Okta refused to list groups although the app holds okta.groups.read: its admin role may not list groups. Assign the Read-only Administrator role on the app's Admin roles tab, or enter the group IDs to read.",
    "no_groups_found": "No Okta group matched the group prefix. Check the prefix, or enter the group IDs to read.",
    "bad_prefix": "The group prefix is empty or contains quotes, backslashes or control characters.",
    "group_not_found": "Okta has no group with this ID.",
    "too_many_members": "The group has more members than can be read.",
    **ADMIN_GROUP_HINTS,
}


class OktaConfigBody(BaseModel):
    domain: str
    client_id: str
    group_prefix: str = ""
    groups: list[str] | None = None
    membership_mode: str | None = None
    admin_group: str | None = None


class OktaTestBody(BaseModel):
    login: str | None = None


class OktaSourceStatus(BaseModel):
    enabled: bool
    domain: str
    client_id: str
    group_prefix: str
    groups: list[str]
    membership_mode: str
    admin_group: str
    key_present: bool
    public_jwk: dict[str, str] | None
    vault_ready: bool
    bound_users: int
    conflicts: int
    per_user_problems: int
    not_eligible_users: int
    okta_memberships: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_failure_outcome: str | None
    it_request: str
    sync_report: SyncReport = Field(description=SYNC_REPORT_DESCRIPTION)


class OktaTestGroup(BaseModel):
    id: str
    name: str
    type: str
    mirrored: bool


class OktaGroupReport(BaseModel):
    id: str
    name: str
    member_count: int
    error_code: str
    hint: str


class AdminGroupReport(BaseModel):
    id: str
    name: str
    member_count: int | None
    readable: bool | None
    login_is_member: bool
    error_code: str
    hint: str


class OktaTestResult(BaseModel):
    ok: bool
    enabled: bool
    error_code: str
    hint: str
    okta_user_id: str
    login: str
    groups: list[OktaTestGroup]
    group_reports: list[OktaGroupReport] = []
    discovery_path: str = ""
    listing_error_code: str = ""
    listing_hint: str = ""
    admin_group: AdminGroupReport | None = None


class OktaStateBody(BaseModel):
    enabled: bool


class OktaStateResult(BaseModel):
    enabled: bool
    removed_memberships: int
    test: OktaTestResult | None


class OktaBinding(BaseModel):
    user_id: str
    email: str
    external_id: str | None
    login_at_link: str | None
    last_outcome: str | None
    attempted_at: datetime | None
    synced_at: datetime | None


class OktaBindings(BaseModel):
    bindings: list[OktaBinding]


def _repo():
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo()


def _it_request(public_jwk: dict | None, group_centric: bool = False) -> str:
    import json

    key_text = json.dumps(public_jwk, indent=2) if public_jwk else "(generate a key first)"
    return (
        "Okta service app for reading group memberships\n"
        "1. Applications > Create App Integration > API Services.\n"
        "2. Client authentication: Public key / Private key. Add key, then paste this public key:\n"
        f"{key_text}\n"
        + (
            f"3. Okta API Scopes tab: grant okta.groups.read (read-only, limited to the groups {get_instance_brand_short()} may read). Send back the Client ID.\n"
            if group_centric
            else "3. Okta API Scopes tab: grant okta.users.read.\n"
            "4. Admin roles tab: assign Read-only Administrator. Send back the Client ID.\n"
        )
    )


def _status() -> OktaSourceStatus:
    from app.secrets_vault import can_store_secrets

    repo = _repo()
    stats = repo.stats(okta.SOURCE)
    cfg = okta_config.load()
    signing_key = okta_config.signing_key_pem()
    public = okta_keys.public_jwk(signing_key) if signing_key else None
    return OktaSourceStatus(
        enabled=cfg.enabled,
        domain=cfg.domain,
        client_id=cfg.client_id,
        group_prefix=cfg.group_prefix,
        groups=list(cfg.groups),
        membership_mode=cfg.membership_mode,
        admin_group=cfg.admin_group,
        key_present=bool(signing_key),
        public_jwk=public,
        vault_ready=can_store_secrets(),
        it_request=_it_request(public, cfg.group_centric),
        okta_memberships=repo.membership_count(okta.SOURCE),
        sync_report=load_sync_report("okta"),
        **stats,
    )


def _write(values: dict[str, Any], source: str = "okta") -> None:
    from app.api.admin import _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _overlay_write_lock:
        reset_cache()
        _write_overlay_sections(config_path, {okta_config.SECTION: {source: values}})
        reset_cache()


def _probe_result(result: okta.ProbeResult, *, enabled: bool) -> OktaTestResult:
    return OktaTestResult(
        ok=result.ok,
        enabled=enabled,
        error_code=result.error_code,
        hint=with_brand(_HINTS.get(result.error_code, "")),
        okta_user_id=result.okta_user_id,
        login=result.login,
        groups=[OktaTestGroup(id=g.id, name=g.name, type=g.type, mirrored=g.mirrored) for g in result.groups],
        group_reports=[
            OktaGroupReport(
                id=r.id,
                name=r.name,
                member_count=r.member_count,
                error_code=r.error_code,
                hint=with_brand(_HINTS.get(r.error_code, "")),
            )
            for r in result.group_reports
        ],
        discovery_path=result.discovery_path,
        listing_error_code=result.listing_error,
        listing_hint=with_brand(_HINTS.get(result.listing_error, "")),
        admin_group=admin_group_report(result.admin_group, _HINTS),
    )


def admin_group_report(report: DirectoryAdminGroupReport | None, hints: dict[str, str]) -> AdminGroupReport | None:
    if report is None:
        return None
    return AdminGroupReport(
        id=report.id,
        name=report.name,
        member_count=report.member_count,
        readable=report.readable,
        login_is_member=report.login_is_member,
        error_code=report.error_code,
        hint=with_brand(hints.get(report.error_code, "")),
    )


@router.get("", response_model=OktaSourceStatus)
def get_okta_source(user: dict = Depends(require_admin)) -> OktaSourceStatus:
    """Settings, key presence and health of the Okta group source, and `sync_report`: `groups` and `people`, each saying in words what works and what does not (`state`, `summary`) and, for a missing permission, which one to grant, where and what does not work until then; `people` is `off` while directory sync is off. Never returns the signing key."""
    status = _status()
    log_safe(user_id=user.get("id"), action="group_source.read", resource=RESOURCE)
    return status


@router.put("/config", response_model=OktaSourceStatus)
def put_okta_config(body: OktaConfigBody, user: dict = Depends(require_super_admin)) -> OktaSourceStatus:
    """Save the Okta domain, client ID, group prefix, membership mode, optional fallback group IDs and optional admin group. Changing the domain, client ID, mode or group IDs turns the source off. Mode `group` discovers groups by prefix and reads their members; `user` (the default) reads each user's groups. `admin_group` is an Okta group ID: its members get the Admin role (a membership the source writes and removes with the group's); changing it does not turn the source off and takes effect at each person's next refresh. Omitted `groups`, `membership_mode` and `admin_group` stay as they are; an empty `admin_group` clears it."""
    _repo()
    domain = body.domain.strip()
    problem = okta_config.domain_error(domain)
    if problem:
        raise HTTPException(status_code=422, detail=f"domain: {problem}")
    client_id = body.client_id.strip()
    current = okta_config.load()
    values: dict[str, Any] = {"domain": domain, "client_id": client_id, "group_prefix": body.group_prefix.strip()}
    prefix_problem = okta_config.prefix_error(values["group_prefix"])
    if prefix_problem and (body.membership_mode or current.membership_mode) == "group":
        raise HTTPException(status_code=422, detail=f"group_prefix: {prefix_problem}")
    if body.membership_mode is not None:
        if body.membership_mode not in okta_config.MEMBERSHIP_MODES:
            raise HTTPException(status_code=422, detail="membership_mode: must be 'user' or 'group'")
        values["membership_mode"] = body.membership_mode
        if body.membership_mode != current.membership_mode:
            values["enabled"] = False
    if body.groups is not None:
        groups = okta_config.parse_groups(body.groups)
        problem = okta_config.groups_error(groups)
        if problem:
            raise HTTPException(status_code=422, detail=f"groups: {problem}")
        values["groups"] = list(groups)
        if groups != current.groups:
            values["enabled"] = False
    if values.get("membership_mode", current.membership_mode) == "group" and not (
        values["group_prefix"] or values.get("groups", list(current.groups))
    ):
        raise HTTPException(status_code=422, detail="membership_mode: group mode needs a group prefix or group IDs")
    if body.admin_group is not None:
        admin_group = body.admin_group.strip()
        problem = okta_config.admin_group_error(admin_group)
        if problem:
            raise HTTPException(status_code=422, detail=f"admin_group: {problem}")
        values["admin_group"] = admin_group
    if (domain, client_id) != (current.domain, current.client_id):
        values["enabled"] = False
    _write(values)
    log_safe(
        user_id=user["id"],
        action="group_source.config_update",
        resource=RESOURCE,
        params={
            "domain": domain,
            "client_id": client_id,
            "group_prefix": values["group_prefix"],
            "groups": values.get("groups", list(current.groups)),
            "admin_group": values.get("admin_group", current.admin_group),
        },
    )
    return _status()


@router.post("/key", response_model=OktaSourceStatus)
def rotate_okta_key(user: dict = Depends(require_super_admin)) -> OktaSourceStatus:
    """Generate a new signing key, store the private part in the vault and return the public part. Turns the source off."""
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    _repo()
    signing_key = okta_keys.generate_signing_key()
    try:
        system_secrets_repo().upsert(okta_config.VAULT_KEY, signing_key)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before generating a key",
        ) from exc
    _write({"enabled": False})
    okta.reset_clients()
    log_safe(
        user_id=user["id"],
        action="group_source.key_rotate",
        resource=RESOURCE,
        params={"kid": okta_keys.public_jwk(signing_key)["kid"]},
    )
    return _status()


@router.post("/test", response_model=OktaTestResult)
@_rate_limiter.limit("20/hour")
def test_okta_source(request: Request, body: OktaTestBody, user: dict = Depends(require_admin)) -> OktaTestResult:
    """Look one login up in Okta and list its groups. Writes nothing."""
    _repo()
    login = (body.login or user["email"]).strip()
    result = okta.probe(login)
    log_safe(
        user_id=user["id"],
        action="group_source.test",
        resource=RESOURCE,
        params={"login": login, "ok": result.ok, "error_code": result.error_code, "groups": len(result.groups)},
    )
    return _probe_result(result, enabled=okta_config.load().enabled)


def _turn_on(user: dict) -> OktaStateResult:
    result = okta.probe(user["email"])
    if result.ok:
        _write({"enabled": True})
    log_safe(
        user_id=user["id"],
        action="group_source.enable",
        resource=RESOURCE,
        params={"ok": result.ok, "error_code": result.error_code},
        result="success" if result.ok else "error:test_failed",
    )
    enabled = okta_config.load().enabled
    return OktaStateResult(enabled=enabled, removed_memberships=0, test=_probe_result(result, enabled=enabled))


def _turn_off(user: dict) -> OktaStateResult:
    repo = _repo()
    _write({"enabled": False})
    removed = repo.purge_source(okta.SOURCE)
    log_safe(
        user_id=user["id"],
        action="group_source.disable",
        resource=RESOURCE,
        params={"removed_memberships": removed},
    )
    return OktaStateResult(enabled=False, removed_memberships=removed, test=None)


@router.put("/state", response_model=OktaStateResult)
@_rate_limiter.limit("20/hour")
def set_okta_source_state(
    request: Request, body: OktaStateBody, user: dict = Depends(require_super_admin)
) -> OktaStateResult:
    """Turn the source on or off. On runs the test for the caller's own login and enables only if it passes; off removes every membership the source wrote, groups and their grants stay."""
    _repo()
    return _turn_on(user) if body.enabled else _turn_off(user)


@router.get("/bindings", response_model=OktaBindings)
def list_okta_bindings(
    only_conflicts: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(require_admin),
) -> OktaBindings:
    """Accounts bound to an Okta user, or only those in conflict."""
    rows = _repo().list_bindings(okta.SOURCE, only_conflicts=only_conflicts, limit=limit, offset=offset)
    log_safe(
        user_id=user.get("id"),
        action="group_source.bindings_read",
        resource=RESOURCE,
        params={"only_conflicts": only_conflicts, "count": len(rows)},
    )
    return OktaBindings(bindings=[OktaBinding(**row) for row in rows])


@router.delete("/bindings/{user_id}", status_code=204)
def unlink_okta_binding(user_id: str, user: dict = Depends(require_super_admin)) -> None:
    """Forget an account's Okta binding and remove its Okta memberships; the next refresh matches by login again."""
    if not _repo().unlink(user_id, okta.SOURCE):
        raise HTTPException(status_code=404, detail="binding_not_found")
    log_safe(user_id=user["id"], action="group_source.binding_unlink", resource=f"{RESOURCE}:{user_id}")
