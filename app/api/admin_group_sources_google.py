from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.admin_group_sources import _write
from app.api.directory_sync_report import SYNC_REPORT_DESCRIPTION, SyncReport, load_sync_report
from app.auth.access import require_admin
from app.auth.group_sources import google, google_config
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.super_admin import require_super_admin
from app.instance_config import get_instance_brand_short, with_brand
from src.audit_helpers import log_safe


def _require_switch() -> None:
    if not google_config.switch_on():
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(
    prefix="/api/admin/group-sources/google",
    tags=["admin-group-sources"],
)

RESOURCE = "group_source:google"
SCOPE = "admin.directory.group.readonly"

_HINTS = {
    "not_configured": "Enter the Workspace admin address, and store a service-account key or run {brand} on GCP with a service account.",
    "bad_key": "The stored service-account key cannot be used. Store the JSON key file of the service account again.",
    "delegation_denied": f"Google refused to let the service account impersonate the admin. Add its client ID under Domain-wide delegation in the Workspace admin console with the scope {SCOPE}.",
    "token_rejected": "Google did not issue a token. Check the admin address, the service account and the server clock.",
    "permission_missing": "Google issued a token, so the delegation entry has the scope, but the admin address may not read groups. Use a Workspace admin that may read groups, and check that the Admin SDK API is enabled for the project.",
    "user_not_found": "Workspace has no user with this address.",
    "rate_limited": "The Admin SDK is rate limiting requests. Try again in a minute.",
    "server_error": "The Admin SDK answered with a server error. Try again later.",
    "network": "The Admin SDK could not be reached from this server.",
    "bad_response": "The Admin SDK answered in an unexpected format.",
    "admin_group_skipped": "The group prefix skips this group, so nobody gets Admin from it. Change the prefix so it matches the group.",
}


class GoogleConfigBody(BaseModel):
    subject: str
    sa_email: str = ""
    group_prefix: str = ""
    admin_group: str | None = None


class GoogleKeyBody(BaseModel):
    value: str


class GoogleTestBody(BaseModel):
    login: str | None = None


class GoogleEnvironment(BaseModel):
    active: bool
    enabled: bool
    subject: str
    sa_email: str
    group_prefix: str
    admin_group: str


class GoogleSourceStatus(BaseModel):
    managed: bool
    enabled: bool
    subject: str
    sa_email: str
    group_prefix: str
    admin_group: str
    environment: GoogleEnvironment
    key_present: bool
    key_client_email: str | None
    vault_ready: bool
    synced_users: int
    google_memberships: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_failure_outcome: str | None
    it_request: str
    sync_report: SyncReport = Field(description=SYNC_REPORT_DESCRIPTION)


class GoogleTestGroup(BaseModel):
    email: str
    matches_prefix: bool


class GoogleAdminGroupReport(BaseModel):
    email: str
    in_groups: bool
    matches_prefix: bool
    error_code: str
    hint: str


class GoogleTestResult(BaseModel):
    ok: bool
    enabled: bool
    error_code: str
    hint: str
    login: str
    groups: list[GoogleTestGroup]
    admin_group: GoogleAdminGroupReport | None = None
    would_deny_sign_in: bool = False


class GoogleStateBody(BaseModel):
    enabled: bool


class GoogleStateResult(BaseModel):
    enabled: bool
    removed_memberships: int
    test: GoogleTestResult | None


def _repo():
    from src.repositories import google_group_sync_state_repo

    return google_group_sync_state_repo()


def _save(values: dict[str, Any]) -> None:
    _write(values, source=google_config.KEY)


def _it_request(key: dict | None, subject: str) -> str:
    client_id = (key or {}).get("client_id")
    return (
        "Google Workspace access for reading group memberships\n"
        "1. Google Cloud console > IAM > Service accounts: create a service account (or reuse one) in a project "
        "where the Admin SDK API is enabled.\n"
        f"2. Either create a JSON key for it and send the file back, or, when {get_instance_brand_short()} runs on GCP, attach the service "
        "account to the VM and grant it the Service Account Token Creator role on itself (no key needed).\n"
        "3. Workspace admin console > Security > API controls > Domain-wide delegation > Add new: the service "
        f"account's client ID{f' ({client_id})' if client_id else ''} with the scope "
        f"https://www.googleapis.com/auth/{SCOPE}.\n"
        "4. Send back the email address of a Workspace admin that may read directory groups; the service account "
        "impersonates this person.\n" + (f"Admin address on file: {subject}\n" if subject else "")
    )


def _status() -> GoogleSourceStatus:
    from app.secrets_vault import can_store_secrets

    repo = _repo()
    saved = google_config.saved()
    env = google_config.environment()
    managed = google_config.managed()
    key = google_config.service_account_key()
    return GoogleSourceStatus(
        managed=managed,
        enabled=google_config.load().enabled,
        subject=saved.subject,
        sa_email=saved.sa_email,
        group_prefix=saved.group_prefix,
        admin_group=saved.admin_group,
        environment=GoogleEnvironment(
            active=not managed,
            enabled=env.enabled,
            subject=env.subject,
            sa_email=env.sa_email,
            group_prefix=env.group_prefix,
            admin_group=env.admin_group,
        ),
        key_present=google_config.key_present(),
        key_client_email=str(key["client_email"]) if key else None,
        vault_ready=can_store_secrets(),
        google_memberships=repo.membership_count(),
        it_request=_it_request(key, saved.subject or env.subject),
        sync_report=load_sync_report("google"),
        **repo.stats(),
    )


def _probe_result(result: google.ProbeResult, *, enabled: bool) -> GoogleTestResult:
    admin = result.admin_group
    return GoogleTestResult(
        ok=result.ok,
        enabled=enabled,
        error_code=result.error_code,
        hint=with_brand(hint) if (hint := _HINTS.get(result.error_code) or result.error_detail) else hint,
        login=result.login,
        groups=[GoogleTestGroup(email=g.email, matches_prefix=g.matches_prefix) for g in result.groups],
        admin_group=GoogleAdminGroupReport(
            email=admin.email,
            in_groups=admin.in_groups,
            matches_prefix=admin.matches_prefix,
            error_code=admin.error_code,
            hint=with_brand(_HINTS.get(admin.error_code, "")),
        )
        if admin
        else None,
        would_deny_sign_in=result.would_deny_sign_in,
    )


def _test_config() -> google_config.GoogleConfig:
    return google.effective_for_test(
        google_config.saved(),
        google_config.environment(),
        taken_over=google_config.has_enabled_key(),
        admin_group_saved=google_config.admin_group_saved(),
    )


@router.get("", response_model=GoogleSourceStatus)
def get_google_source(user: dict = Depends(require_admin), _on: None = Depends(_require_switch)) -> GoogleSourceStatus:
    """Settings, key presence and health of the Google Workspace group source: `managed` says whether the settings come from instance.yaml or from the environment variables, `environment` shows the environment values, `key_client_email` is the stored service account's address, and `sync_report` holds `groups` and `people`, each saying in words what works and what does not (`state`, `summary`) and, for a missing permission, which one to grant, where and what does not work until then; `people` is `off` while directory sync is off. Never returns key material."""
    status = _status()
    log_safe(user_id=user.get("id"), action="group_source.read", resource=RESOURCE)
    return status


@router.put("/config", response_model=GoogleSourceStatus)
def put_google_config(
    body: GoogleConfigBody, user: dict = Depends(require_super_admin), _on: None = Depends(_require_switch)
) -> GoogleSourceStatus:
    """Save the Workspace admin address, optional service account (keyless path), group prefix and optional admin group (a Workspace group email: its members get the Admin role). Writes only instance.yaml and never `enabled`, so an instance on the environment variables stays on them until the source is turned on. Changing the admin address while the source is managed and on turns it off, without removing memberships. An omitted `admin_group` stays as it is; an empty one clears it."""
    _repo()
    subject = body.subject.strip()
    sa_email = body.sa_email.strip()
    group_prefix = body.group_prefix.strip().lower()
    problems = [
        ("subject", google_config.subject_error(subject)),
        ("sa_email", google_config.sa_email_error(sa_email)),
        ("group_prefix", google_config.prefix_error(group_prefix)),
    ]
    values: dict[str, Any] = {"subject": subject, "sa_email": sa_email, "group_prefix": group_prefix}
    if body.admin_group is not None:
        values["admin_group"] = body.admin_group.strip().lower()
        problems.append(("admin_group", google_config.admin_group_error(values["admin_group"])))
    for field, problem in problems:
        if problem:
            raise HTTPException(status_code=422, detail=f"{field}: {problem}")
    current = google_config.saved()
    if google_config.managed() and current.enabled and subject != current.subject:
        values["enabled"] = False
    _save(values)
    log_safe(
        user_id=user["id"],
        action="group_source.config_update",
        resource=RESOURCE,
        params={
            "subject": subject,
            "sa_email": sa_email,
            "group_prefix": group_prefix,
            "admin_group": values.get("admin_group", current.admin_group),
        },
    )
    return _status()


@router.put("/service-account-key", status_code=204)
def set_google_service_account_key(
    body: GoogleKeyBody, user: dict = Depends(require_super_admin), _on: None = Depends(_require_switch)
) -> None:
    """Store or rotate the service account's JSON key in the vault. Write-only; the value is never returned. The key must be a service-account key file."""
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    _repo()
    value = body.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="key value required")
    try:
        google_config.parse_service_account_key(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"value: {exc}") from exc
    try:
        system_secrets_repo().upsert(google_config.VAULT_KEY, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="group_source.secret_set", resource=RESOURCE)


@router.delete("/service-account-key", status_code=204)
def clear_google_service_account_key(
    user: dict = Depends(require_super_admin), _on: None = Depends(_require_switch)
) -> None:
    """Remove the stored service-account key. The source falls back to the keyless path on GCP and is not turned off."""
    from src.repositories import system_secrets_repo

    _repo()
    system_secrets_repo().delete(google_config.VAULT_KEY)
    log_safe(user_id=user["id"], action="group_source.secret_clear", resource=RESOURCE)


@router.post("/test", response_model=GoogleTestResult)
@_rate_limiter.limit("20/hour")
def test_google_source(
    request: Request,
    body: GoogleTestBody,
    user: dict = Depends(require_admin),
    _on: None = Depends(_require_switch),
) -> GoogleTestResult:
    """List the groups of one address with the saved settings and the stored key, each marked with whether it matches the group prefix, plus a report on the admin group. Settings not saved yet fall back to the environment values while the instance has not taken over. Writes nothing."""
    _repo()
    login = (body.login or user["email"]).strip()
    result = google.probe(login, _test_config())
    log_safe(
        user_id=user["id"],
        action="group_source.test",
        resource=RESOURCE,
        params={"login": login, "ok": result.ok, "error_code": result.error_code, "groups": len(result.groups)},
    )
    return _probe_result(result, enabled=google_config.load().enabled)


def _turn_on(user: dict) -> GoogleStateResult:
    cfg = _test_config()
    result = google.probe(user["email"], cfg)
    if result.ok:
        values: dict[str, Any] = {"enabled": True}
        if not google_config.has_enabled_key():
            values.update(
                subject=cfg.subject,
                sa_email=cfg.sa_email,
                group_prefix=cfg.group_prefix,
                admin_group=cfg.admin_group,
            )
        _save(values)
    log_safe(
        user_id=user["id"],
        action="group_source.enable",
        resource=RESOURCE,
        params={"ok": result.ok, "error_code": result.error_code},
        result="success" if result.ok else "error:test_failed",
    )
    enabled = google_config.load().enabled
    return GoogleStateResult(enabled=enabled, removed_memberships=0, test=_probe_result(result, enabled=enabled))


def _turn_off(user: dict) -> GoogleStateResult:
    repo = _repo()
    _save({"enabled": False})
    removed = repo.purge_memberships()
    log_safe(
        user_id=user["id"],
        action="group_source.disable",
        resource=RESOURCE,
        params={"removed_memberships": removed},
    )
    return GoogleStateResult(enabled=False, removed_memberships=removed, test=None)


@router.put("/state", response_model=GoogleStateResult)
@_rate_limiter.limit("20/hour")
def set_google_source_state(
    request: Request,
    body: GoogleStateBody,
    user: dict = Depends(require_super_admin),
    _on: None = Depends(_require_switch),
) -> GoogleStateResult:
    """Turn the source on or off. On runs the test for the caller's own address with the saved settings (blank ones copied from the environment while the instance has not taken over) and enables only if it passes; from then on the instance.yaml settings replace the environment variables. Off removes every `google_sync` membership while groups and their grants stay, and the group-prefix sign-in gate no longer applies; the source stays off until turned on again."""
    _repo()
    return _turn_on(user) if body.enabled else _turn_off(user)
