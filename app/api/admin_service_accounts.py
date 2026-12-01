"""Service-account identities — admin CRUD + PAT issuance (issue #1534).

A service account is a `users` row flagged `kind='service'` (PG-only —
`users.kind`, A3 ratchet, `migrations/versions/0096_users_kind.py`): a
headless caller (CI, an integration, a bot) that holds its OWN group grants
and mints its OWN independently-revocable PATs, and can never sign in
interactively or land in the Admin group (see `app/auth/jwt.py` and
`src/repositories/user_group_members(_pg).py` for those two guards).

Every route here requires the Postgres app-state backend — declared ONCE as
a router-level dependency rather than repeated per handler, so a DuckDB-
backed instance answers a clean, typed 501 on all five routes uniformly
(`RequiresPostgresBackend`), not just the two the dynamic parity sweep would
otherwise catch on its own (path-param routes are out of scope for that
sweep by construction).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api._display_name import DISPLAY_NAME_MAX_LEN, require_visible_display_name
from app.api._plain_name import plain_name
from app.api.data_apps_identity import revoke_account_credentials
from app.api.server_config_layout import setting_path
from app.api.tokens import (
    DEFAULT_PAT_TTL_DAYS,
    SELF_SERVICE_SCOPES,
    CreateTokenRequest,
    CreateTokenResponse,
    mint_pat,
    require_allowed_pat_scope,
)
from app.auth.access import require_admin
from app.auth.group_sources import group_labels
from app.auth.dependencies import require_session_token
from app.auth.pat_resolver import TELEMETRY_SCOPE
from app.auth.super_admin import guard_protected_account
from app.auth.token_scopes import InvalidTokenScope, normalize_scopes, scopes_of
from app.resource_types import ResourceType
from app.switches import get_switch, switch_value
from src.audit_helpers import log_safe
from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP, SYSTEM_SUPER_ADMIN_GROUP
from src.grant_sources import describe as describe_grant_source
from src.grant_sources import resolve_source
from src.repositories import (
    RequiresPostgresBackend,
    access_token_repo,
    data_apps_repo,
    data_packages_repo,
    file_corpora_repo,
    mcp_sources_repo,
    resource_grants_repo,
    use_pg,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.service_accounts import (
    SERVICE_ACCOUNT_EMAIL_DOMAIN,
    SERVICE_ACCOUNTS_V2_SWITCH,
    default_token_ttl_days,
    is_service_account,
    own_group_name,
    right_display_name,
    service_accounts_v2_enabled,
)

# Same shape as agents_admin.py's _SLUG_RE — lowercase, digits, hyphens.
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _require_pg_backend(admin: dict = Depends(require_admin)) -> None:
    if not use_pg():
        raise RequiresPostgresBackend("service_accounts")


router = APIRouter(
    prefix="/api/admin/service-accounts",
    tags=["service-accounts"],
    dependencies=[Depends(_require_pg_backend)],
)


PURPOSE_MAX_LENGTH = 500
_SERVICE_ACCOUNT_PAT_SCOPES = SELF_SERVICE_SCOPES | {TELEMETRY_SCOPE}
_SERVICE_ACCOUNT_PAT_SCOPE_ERROR = "scope must be 'general', 'bootstrap-analyst' or 'telemetry'"


JOB_SCOPES_FIELD = Field(
    default=None,
    description="What the jobs of the apps bound to this account may do beyond reading data: "
    "`write:own-groups` (manage its own groups), `read:user-lookup` (find users), `write:service-problems` "
    "(report service problems to admins) and `write:access-policies` (write the access policy of tables an admin "
    "allowed). "
    "Agnes puts them only on a job run's own token, never on a token minted by hand. Needs App jobs.",
)


class CreateServiceAccountRequest(BaseModel):
    name: str
    slug: str
    purpose: str | None = Field(default=None, max_length=PURPOSE_MAX_LENGTH)
    owner_group_id: str | None = None
    create_group: bool | None = None
    job_scopes: list[str] | None = JOB_SCOPES_FIELD


class ServiceAccountResponse(BaseModel):
    id: str
    name: str | None = None
    email: str
    active: bool
    created_at: str
    deactivated_at: str | None = None
    token_count: int = 0
    last_used_at: str | None = None
    soonest_expiry: str | None = None
    purpose: str | None = None
    owner_group_id: str | None = None
    owner_group_name: str | None = None
    group_id: str | None = None
    job_scopes: list[str] = Field(
        default_factory=list, description="What the jobs of the apps bound to this account may do beyond reading data."
    )


class ServiceAccountGroup(BaseModel):
    id: str
    name: str
    is_own_group: bool
    source: str | None = None
    added_at: str | None = None


class ServiceAccountRight(BaseModel):
    group_id: str
    group_name: str | None = None
    resource_type: str
    resource_type_display: str = Field(
        description="The right's name as the Access page shows it, such as `Data packages`."
    )
    resource_id: str
    display_name: str | None = None
    source: str | None = None
    source_label: str | None = Field(
        default=None,
        description="Which writer made the grant when it was not made by hand on the Access page, such as `Mirrored "
        "from SharePoint permissions`; empty for a grant made there.",
    )
    assigned_at: str | None = None


class MintServiceAccountTokenRequest(CreateTokenRequest):
    expires_in_days: int | None = Field(
        default=None,
        description="Days the token lasts, at most 365. Leave it out for the instance's service account token "
        "lifetime (`service_accounts.default_token_ttl_days`, 90 days by default); `null` with `scope: telemetry` "
        "never expires.",
    )


class ServiceAccountToken(BaseModel):
    id: str
    name: str
    scope: str | None = Field(
        default=None,
        description=(
            "Scope set at issuance. `general` follows the account's access. `bootstrap-analyst` lasts at most one hour. "
            "`telemetry` is limited to telemetry ingestion."
        ),
    )
    scopes: list[str] = Field(
        default_factory=list,
        description="The token scopes; empty when the token reaches everything the account's grants allow.",
    )
    created_at: str | None = None
    expires_at: str | None = None
    last_used_at: str | None = None
    last_used_ip: str | None = None
    revoked_at: str | None = None


class ServiceAccountAppJob(BaseModel):
    name: str
    schedule: str = Field(description="When the job runs, as its app's `agnes-config/jobs.json` says.")
    last_run_status: str | None = Field(
        default=None,
        description="`running`, `succeeded`, `failed`, `timed_out` or `lost`; null when the job has not run yet.",
    )
    last_run_at: datetime | None = Field(default=None, description="When its last run started.")
    last_run_summary: str = Field(default="", description="The last line its last run printed.")


class ServiceAccountBoundApp(BaseModel):
    slug: str
    name: str
    state: str
    state_label: str = Field(description="The app's state in words, as its page shows it, such as `not deployed`.")
    jobs: list[ServiceAccountAppJob] = Field(
        default_factory=list, description="The app's jobs, each with its last run; they run as this account."
    )


class ServiceAccountDetailResponse(ServiceAccountResponse):
    groups: list[ServiceAccountGroup] = Field(default_factory=list)
    rights: list[ServiceAccountRight] = Field(
        default_factory=list, description="Every grant of the groups the account is in."
    )
    tokens: list[ServiceAccountToken] = Field(default_factory=list)
    bound_apps: list[ServiceAccountBoundApp] = Field(
        default_factory=list, description="The hosted apps an admin bound to this account, which run as it."
    )


def _bound_apps(account_id: str) -> list[ServiceAccountBoundApp]:
    from app.api.data_apps import state_label
    from app.services.data_app_jobs import jobs_by_app

    rows = data_apps_repo().list_for_service_account(account_id)
    jobs = jobs_by_app([str(r["id"]) for r in rows])
    return [
        ServiceAccountBoundApp(
            slug=r["slug"],
            name=r["name"],
            state=r["state"],
            state_label=state_label(r["state"]),
            jobs=[ServiceAccountAppJob(**job) for job in jobs.get(str(r["id"]), [])],
        )
        for r in rows
    ]


def _text(value: Any) -> str | None:
    return str(value) if value else None


def _to_response(row: dict) -> ServiceAccountResponse:
    profile = service_accounts_v2_enabled()
    return ServiceAccountResponse(
        id=row["id"],
        name=row.get("name"),
        email=row["email"],
        active=bool(row.get("active", True)),
        created_at=str(row.get("created_at") or ""),
        deactivated_at=str(row["deactivated_at"]) if row.get("deactivated_at") else None,
        token_count=int(row.get("token_count") or 0),
        last_used_at=str(row["last_used_at"]) if row.get("last_used_at") else None,
        soonest_expiry=str(row["soonest_expiry"]) if row.get("soonest_expiry") else None,
        purpose=row.get("purpose") if profile else None,
        owner_group_id=row.get("owner_group_id") if profile else None,
        owner_group_name=group_labels.group_label(row.get("owner_group_name")) or None if profile else None,
        group_id=row.get("group_id") if profile else None,
        job_scopes=_stored_job_scopes(row),
    )


def _stored_job_scopes(row: dict) -> list[str]:
    value = row.get("job_scopes")
    if isinstance(value, str):
        value = json.loads(value)
    return [str(scope) for scope in value] if isinstance(value, list) else []


def _revoke_job_runs(account_id: str) -> list[str]:
    from app.services.data_app_jobs import revoke_running_run_credentials

    slugs: list[str] = []
    for row in data_apps_repo().list_for_service_account(account_id):
        if revoke_running_run_credentials(row):
            slugs.append(str(row["slug"]))
    return slugs


def _clean_job_scopes(requested: list[str] | None, *, existing: list[str] | None = None) -> list[str]:
    from app.auth.token_scopes import SERVER_MINTED_SCOPES
    from src.data_apps.jobs import jobs_enabled

    if not jobs_enabled():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "data_app_jobs_disabled",
                "message": "Job rights of service accounts need App jobs, which are switched off.",
                "setting_href": setting_path("features.data_app_jobs"),
            },
        )
    scopes = sorted(set(requested or []))
    if "write:access-policies" in scopes and "write:access-policies" not in (existing or []):
        _require_policy_writer_switch()
    unknown = [scope for scope in scopes if scope not in SERVER_MINTED_SCOPES]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "job_scope_invalid",
                "scope": unknown[0],
                "allowed": sorted(SERVER_MINTED_SCOPES),
                "message": f"{unknown[0]!r} is not a job right; use any of {', '.join(sorted(SERVER_MINTED_SCOPES))}.",
            },
        )
    return scopes


def _v2_disabled() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "service_accounts_v2_disabled",
            "message": "Owner groups, purposes, own groups, token scopes and the detail view of service accounts "
            "are switched off.",
            "setting_href": setting_path(".".join(get_switch(SERVICE_ACCOUNTS_V2_SWITCH).config_keys)),
        },
    )


def _owner_group_id(requested: str | None) -> str | None:
    groups = user_groups_repo()
    if requested is None:
        admin_group = groups.get_by_name(SYSTEM_ADMIN_GROUP)
        return admin_group["id"] if admin_group else None
    group = groups.get(requested)
    if group is None:
        raise HTTPException(
            status_code=404, detail={"error": "group_not_found", "message": f"No group has the id {requested!r}."}
        )
    if group.get("is_system") and group.get("name") in (SYSTEM_EVERYONE_GROUP, SYSTEM_SUPER_ADMIN_GROUP):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "owner_group_invalid",
                "message": f"{group['name']!r} cannot be named as the owner of a service account: name a team's "
                "group, or leave the owner out and Admin owns it.",
            },
        )
    return str(group["id"])


def _clean_purpose(purpose: str | None) -> str | None:
    return (purpose or "").strip() or None


def _create_own_group(email: str, name: str, admin: dict) -> str:
    group = user_groups_repo().create(
        name=name,
        description=f"The grants of the service account {email}.",
        created_by=admin.get("email"),
    )
    return str(group["id"])


def _display_name(resource_type: str, resource_id: str) -> str | None:
    lookups = {
        ResourceType.DATA_PACKAGE.value: data_packages_repo,
        ResourceType.COLLECTION.value: file_corpora_repo,
        ResourceType.MCP_SOURCE.value: mcp_sources_repo,
    }
    factory = lookups.get(resource_type)
    row = factory().get(resource_id) if factory else None
    return row.get("name") if row else None


def _source_label(grant: dict) -> str | None:
    described = describe_grant_source(
        resolve_source(grant.get("source"), grant.get("assigned_by")), grant["resource_type"]
    )
    return described["label"] if described else None


def _requested_scopes(requested: list[str] | None) -> list[str]:
    if not requested:
        return []
    if not service_accounts_v2_enabled():
        raise _v2_disabled()
    try:
        return normalize_scopes(requested)
    except InvalidTokenScope as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "token_scope_invalid", "scope": exc.scope_id, "message": str(exc)},
        ) from None


def _with_default_expiry(payload: MintServiceAccountTokenRequest) -> CreateTokenRequest:
    if payload.ttl_seconds is not None or "expires_in_days" in payload.model_fields_set:
        return payload
    days = default_token_ttl_days() if service_accounts_v2_enabled() else DEFAULT_PAT_TTL_DAYS
    return payload.model_copy(update={"expires_in_days": days})


def _get_service_account_or_404(service_account_id: str) -> dict:
    row = users_repo().get_by_id(service_account_id)
    if not row or not is_service_account(row):
        raise HTTPException(status_code=404, detail="Service account not found")
    return row


@router.post("", response_model=ServiceAccountResponse, status_code=201)
async def create_service_account(
    payload: CreateServiceAccountRequest,
    admin: dict = Depends(require_admin),
):
    """Create a headless identity: `kind='service'`, `active=true`, a
    synthetic `<slug>@service.local` address, never in the Admin group, owned
    by the Admin group unless `owner_group_id` names another group.

    With service accounts v2 on, it also gets its own group `svc:<slug>` with
    itself as the only member (`create_group: false` skips it; an existing
    group of that name answers `409 group_name_taken`). With it off, sending
    `purpose` or `owner_group_id` answers `409 service_accounts_v2_disabled`."""
    name = plain_name(payload.name, DISPLAY_NAME_MAX_LEN)
    require_visible_display_name(name)
    slug = payload.slug.strip().lower()
    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="slug must be lowercase letters, digits and hyphens (e.g. 'ci-bot')",
        )
    email = f"{slug}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}"
    v2 = service_accounts_v2_enabled()
    if not v2 and {"purpose", "owner_group_id"} & payload.model_fields_set:
        raise _v2_disabled()

    job_scopes = _clean_job_scopes(payload.job_scopes) if "job_scopes" in payload.model_fields_set else []
    repo = users_repo()
    if repo.get_by_email(email):
        raise HTTPException(status_code=409, detail=f"slug '{slug}' is already in use")
    owner_group_id = _owner_group_id(payload.owner_group_id)
    group_name = own_group_name(slug)
    make_group = v2 and payload.create_group is not False
    if make_group and user_groups_repo().get_by_name(group_name):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "group_name_taken",
                "message": f"A group named {group_name!r} already exists; rename it, or create the account without "
                "its own group.",
            },
        )

    account_id = str(uuid.uuid4())
    group_id = _create_own_group(email, group_name, admin) if make_group else None
    try:
        repo.create_service_account(
            id=account_id,
            email=email,
            name=name,
            owner_group_id=owner_group_id,
            purpose=_clean_purpose(payload.purpose),
            own_group_id=group_id,
            job_scopes=job_scopes,
        )
    except Exception:
        if group_id is not None:
            user_groups_repo().delete(group_id)
        raise
    if group_id is not None:
        try:
            user_group_members_repo().add_member(account_id, group_id, source="admin", added_by=admin.get("email"))
        except Exception:
            repo.delete(account_id)
            user_groups_repo().delete(group_id)
            raise

    log_safe(
        user_id=admin["id"],
        action="user.service_account_create",
        resource=f"user:{account_id}",
        params={
            "slug": slug,
            "name": name,
            "owner_group_id": owner_group_id,
            "group_id": group_id,
            "job_scopes": job_scopes,
        },
    )
    return _to_response(repo.get_service_account(account_id))


@router.get("", response_model=list[ServiceAccountResponse])
def list_service_accounts(
    admin: dict = Depends(require_admin),
):
    """Every service account with a per-account PAT summary (count,
    `last_used_at`, soonest `expires_at`) — what an operator needs to see
    what breaks before deactivating one."""
    rows = users_repo().list_service_accounts()
    return [_to_response(r) for r in rows]


@router.post("/{service_account_id}/tokens", response_model=CreateTokenResponse, status_code=201)
async def mint_service_account_token(
    service_account_id: str,
    payload: MintServiceAccountTokenRequest,
    admin: dict = Depends(require_admin),
    _session_only: dict = Depends(require_session_token),
):
    """Mint a PAT FOR the service account.

    CRITICAL GATE: admin AND session-token-only (mirrors `POST /auth/tokens`
    — a PAT-authenticated admin gets a typed 403 here too via
    `require_session_token`, preserving the #1292 boundary: durable
    credentials are only ever minted from an interactive session). Reuses
    the exact PAT pipeline `POST /auth/tokens` uses (`app.api.tokens.mint_pat`)
    — the minted row's `user_id` is the SERVICE ACCOUNT's id, `typ` stays
    `"pat"` (nothing here needs a new token kind: pat_resolver's whole
    validity chain — revoked/expired/hash-mismatch/active-check — already
    treats any `users` row as a first-class PAT holder regardless of `kind`).

    With service accounts v2 on, `scopes` narrows the token to the routes
    those token scopes admit (an unknown or malformed one answers `422
    token_scope_invalid` naming it; repeats are folded), and a token minted
    without `expires_in_days` or `ttl_seconds` expires after
    `service_accounts.default_token_ttl_days`. With it off, `scopes` answers
    `409 service_accounts_v2_disabled`.
    """
    account = _get_service_account_or_404(service_account_id)
    guard_protected_account(account["id"], admin)
    require_allowed_pat_scope(payload.scope, _SERVICE_ACCOUNT_PAT_SCOPES, _SERVICE_ACCOUNT_PAT_SCOPE_ERROR)
    if payload.scope == TELEMETRY_SCOPE and payload.ttl_seconds is not None:
        raise HTTPException(
            status_code=400,
            detail="A telemetry token takes expires_in_days, not ttl_seconds; send expires_in_days null for no expiry",
        )
    scopes = _requested_scopes(payload.scopes)
    result = mint_pat(
        account["id"],
        account["email"],
        _with_default_expiry(payload),
        allowed_scopes=_SERVICE_ACCOUNT_PAT_SCOPES,
        invalid_scope_detail=_SERVICE_ACCOUNT_PAT_SCOPE_ERROR,
        scopes=scopes,
    )
    log_safe(
        user_id=admin["id"],
        action="token.create",
        resource=f"token:{result.id}",
        params={
            "name": result.name,
            "surface": payload.surface,
            "scope": payload.scope,
            "scopes": scopes,
            "for_user_id": account["id"],
        },
    )
    return result


class UpdateServiceAccountRequest(BaseModel):
    """What to change on a service account; a field left out stays as it is."""

    active: bool | None = None
    purpose: str | None = Field(default=None, max_length=PURPOSE_MAX_LENGTH)
    owner_group_id: str | None = None
    job_scopes: list[str] | None = JOB_SCOPES_FIELD


@router.patch("/{service_account_id}", response_model=ServiceAccountResponse)
async def update_service_account(
    service_account_id: str,
    payload: UpdateServiceAccountRequest,
    admin: dict = Depends(require_admin),
):
    """Change a service account. `active: false` deactivates it, which stops
    every token it holds at once, and `active: true` turns it back on.
    `purpose` and `owner_group_id` need service accounts v2 (`409
    service_accounts_v2_disabled` while it is off); `owner_group_id: null`
    gives the account back to the Admin group, and naming Everyone
    answers `422 owner_group_invalid`."""
    account = _get_service_account_or_404(service_account_id)
    guard_protected_account(account["id"], admin)
    profile = {"purpose", "owner_group_id"} & payload.model_fields_set
    if profile and not service_accounts_v2_enabled():
        raise _v2_disabled()
    job_scopes = (
        _clean_job_scopes(payload.job_scopes, existing=_stored_job_scopes(account))
        if "job_scopes" in payload.model_fields_set
        else None
    )
    if payload.active is None and not profile and job_scopes is None:
        raise HTTPException(
            status_code=400, detail="Nothing to change: send active, purpose, owner_group_id or job_scopes"
        )
    repo = users_repo()
    stopped_runs: list[str] = []
    if job_scopes is not None and job_scopes != _stored_job_scopes(account):
        repo.set_service_account_job_scopes(account["id"], job_scopes)
        stopped_runs = _revoke_job_runs(account["id"])
    revoked_apps: list[str] = []
    if profile:
        owner_group_id = (
            _owner_group_id(payload.owner_group_id) if "owner_group_id" in profile else account.get("owner_group_id")
        )
        purpose = _clean_purpose(payload.purpose) if "purpose" in profile else account.get("purpose")
        repo.set_service_account_profile(account["id"], owner_group_id, purpose)
    if payload.active is True:
        repo.update(id=account["id"], active=True, deactivated_at=None, deactivated_by=None)
    elif payload.active is False:
        repo.update(
            id=account["id"],
            active=False,
            deactivated_at=datetime.now(UTC),
            deactivated_by=admin["id"],
        )
        revoked_apps = revoke_account_credentials(account["id"])
    if payload.active is None:
        action = "user.service_account_update"
    else:
        action = "user.service_account_activate" if payload.active else "user.service_account_deactivate"
    params: dict[str, Any] = {"email": account["email"], "fields": sorted(payload.model_fields_set)}
    if job_scopes is not None:
        params["job_scopes"] = job_scopes
    if stopped_runs:
        params["job_runs_revoked"] = stopped_runs
    if revoked_apps:
        params["bound_apps"] = revoked_apps
    log_safe(user_id=admin["id"], action=action, resource=f"user:{account['id']}", params=params)
    return _to_response(repo.get_service_account(account["id"]))


@router.get("/{service_account_id}", response_model=ServiceAccountDetailResponse)
def service_account_detail(
    service_account_id: str,
    admin: dict = Depends(require_admin),
):
    """One service account: its owner group and purpose, the groups it is in,
    every grant those groups hold, and its tokens with their scope, expiry
    and last use. Needs
    service accounts v2 (`409 service_accounts_v2_disabled` while it is off)."""
    if not service_accounts_v2_enabled():
        raise _v2_disabled()
    account = _get_service_account_or_404(service_account_id)
    groups = [
        ServiceAccountGroup(
            id=g["id"],
            name=group_labels.group_label(g),
            is_own_group=g["id"] == account.get("own_group_id"),
            source=g.get("source"),
            added_at=_text(g.get("added_at")),
        )
        for g in user_group_members_repo().list_groups_with_meta_for_user(account["id"])
    ]
    group_names = {g.id: g.name for g in groups}
    rights = [
        ServiceAccountRight(
            group_id=grant["group_id"],
            group_name=group_names.get(grant["group_id"]),
            resource_type=grant["resource_type"],
            resource_type_display=right_display_name(grant["resource_type"]),
            resource_id=grant["resource_id"],
            display_name=_display_name(grant["resource_type"], grant["resource_id"]),
            source=grant.get("source"),
            source_label=_source_label(grant),
            assigned_at=_text(grant.get("assigned_at")),
        )
        for grant in resource_grants_repo().list_for_groups(list(group_names), include_everyone=False)
    ]
    tokens = [
        ServiceAccountToken(
            id=t["id"],
            name=t["name"],
            scope=t.get("scopes"),
            scopes=scopes_of(t),
            created_at=_text(t.get("created_at")),
            expires_at=_text(t.get("expires_at")),
            last_used_at=_text(t.get("last_used_at")),
            last_used_ip=t.get("last_used_ip"),
            revoked_at=_text(t.get("revoked_at")),
        )
        for t in access_token_repo().list_for_user(account["id"])
    ]
    summary = _to_response(users_repo().get_service_account(account["id"]) or account)
    return ServiceAccountDetailResponse(
        **summary.model_dump(),
        groups=groups,
        rights=rights,
        tokens=tokens,
        bound_apps=_bound_apps(account["id"]),
    )


@router.get("/{service_account_id}/bound-apps", response_model=list[ServiceAccountBoundApp])
def service_account_bound_apps(
    service_account_id: str,
    admin: dict = Depends(require_admin),
):
    """Every hosted app bound to this service account. Unlike the account
    detail it answers while service accounts v2 is off, because an app can be
    bound with only Service apps on; the account's Deactivate and Delete
    dialogs read it. `404` when the id is not a service account."""
    account = _get_service_account_or_404(service_account_id)
    return _bound_apps(account["id"])


class ArtifactAudienceRequest(BaseModel):
    """``None`` clears the account's authority to back a ``shared`` artifact
    entirely; ``[]`` is a real, narrower value — "may serve no group" — see
    ``src.repositories.users_pg.UsersPgRepository.set_artifact_audience``."""

    group_ids: list[str] | None = None


class ArtifactAudienceResponse(BaseModel):
    service_account_id: str
    group_ids: list[str] | None = None


def _refuse_unknown_groups(group_ids: list[str]) -> None:
    groups = user_groups_repo()
    unknown = [gid for gid in dict.fromkeys(group_ids) if not groups.get(gid)]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "unknown_group",
                "message": (
                    f"No group has the id {', '.join(repr(gid) for gid in unknown)}. "
                    "group_ids takes each group's id, not its name. Nothing was changed."
                ),
                "group_ids": unknown,
            },
        )


@router.put("/{service_account_id}/artifact-audience", response_model=ArtifactAudienceResponse)
async def set_service_account_artifact_audience(
    service_account_id: str,
    payload: ArtifactAudienceRequest,
    admin: dict = Depends(require_admin),
):
    """Name the groups this service account may serve artifact live data to
    (Task 4, spec §2.1/§2.3) — what an artifact's ``shared`` data-mode
    setting and the sharing API's audience rule both check against."""
    account = _get_service_account_or_404(service_account_id)
    _refuse_unknown_groups(payload.group_ids or [])
    users_repo().set_artifact_audience(account["id"], payload.group_ids)
    log_safe(
        user_id=admin["id"],
        action="artifact.audience.update",
        resource=f"user:{account['id']}",
        params={"group_ids": payload.group_ids},
    )
    return ArtifactAudienceResponse(
        service_account_id=account["id"], group_ids=users_repo().artifact_audience(account["id"])
    )


@router.get("/{service_account_id}/artifact-audience", response_model=ArtifactAudienceResponse)
async def get_service_account_artifact_audience(
    service_account_id: str,
    admin: dict = Depends(require_admin),
):
    account = _get_service_account_or_404(service_account_id)
    return ArtifactAudienceResponse(
        service_account_id=account["id"], group_ids=users_repo().artifact_audience(account["id"])
    )


class PolicyTableAllowance(BaseModel):
    table_id: str
    table_name: str
    granted_at: datetime


class PolicyTableList(BaseModel):
    data: list[PolicyTableAllowance]
    has_more: bool = False
    next_cursor: str | None = None


def _require_policy_writer_switch() -> None:
    if not switch_value("synced_row_rules"):
        raise HTTPException(
            status_code=409,
            detail={"error": "synced_row_rules_disabled", "message": "Synced row rules are switched off."},
        )


@router.get("/{service_account_id}/policy-tables", response_model=PolicyTableList)
def list_policy_tables(service_account_id: str, admin: dict = Depends(require_admin)):
    """List the tables whose access policy this service account's jobs may write; this grants no data access."""
    from src.repositories import access_policy_writers_repo

    _require_policy_writer_switch()
    _get_service_account_or_404(service_account_id)
    return PolicyTableList(data=access_policy_writers_repo().list_for_account(service_account_id))


@router.put("/{service_account_id}/policy-tables/{table_id}", response_model=PolicyTableAllowance)
def allow_policy_table(service_account_id: str, table_id: str, admin: dict = Depends(require_admin)):
    """Allow policy writes starting with the next job run; another writer must first be removed."""
    from app.api.admin import _locked_registry_row
    from src.repositories import access_policy_writers_repo

    _require_policy_writer_switch()
    writers = access_policy_writers_repo()
    with _locked_registry_row(table_id) as table:
        account = _get_service_account_or_404(service_account_id)
        if not account.get("active"):
            raise HTTPException(
                status_code=409,
                detail={"code": "access_policy_writer_inactive", "message": "The service account is inactive."},
            )
        if not table:
            raise HTTPException(status_code=404, detail="Table not found")
        if table.get("query_mode") != "remote" and not table.get("server_only"):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "access_policy_table_ineligible",
                    "message": "Access policies require a remote or server-only table.",
                },
            )
        allowance = writers.grant(table_id, service_account_id)
        if allowance["account_id"] != service_account_id:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "access_policy_writer_conflict",
                    "writer_account_id": allowance["account_id"],
                    "message": "Another service account already writes this table's access policy.",
                },
            )
        log_safe(
            user_id=admin["id"],
            action="access_policy.writer.allow",
            resource=f"table:{table_id}",
            params={"account_id": service_account_id},
        )
        return PolicyTableAllowance(table_id=table_id, table_name=table["name"], granted_at=allowance["granted_at"])


@router.delete("/{service_account_id}/policy-tables/{table_id}", status_code=204)
def remove_policy_table(service_account_id: str, table_id: str, admin: dict = Depends(require_admin)) -> None:
    """Revoke policy writes immediately, serialized with any in-flight write to the table."""
    from app.api.admin import _locked_registry_row
    from src.repositories import access_policy_writers_repo

    _require_policy_writer_switch()
    writers = access_policy_writers_repo()
    with _locked_registry_row(table_id) as table:
        _get_service_account_or_404(service_account_id)
        if not table:
            raise HTTPException(status_code=404, detail="Table not found")
        removed = writers.revoke(table_id, service_account_id)
        log_safe(
            user_id=admin["id"],
            action="access_policy.writer.remove",
            resource=f"table:{table_id}",
            params={"account_id": service_account_id, "removed": removed},
        )
