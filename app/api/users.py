"""User management endpoints (#11)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Literal, cast

import duckdb
from argon2 import PasswordHasher
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import exc as sa_exc

from app.api._display_name import normalize_display_name, require_visible_display_name
from app.api.data_apps_identity import revoke_account_credentials
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import _get_db
from app.auth.group_sources import group_labels
from app.auth.super_admin import (
    guard_listed_email,
    guard_protected_account,
    guard_super_admin_change,
    is_super_admin_group,
    is_super_admin_session,
    list_super_admin_members,
    listed_super_admin_accounts,
    require_super_admin,
    require_super_admin_not_agent_token,
    super_admin_mode,
    with_listed_super_admin_membership,
)
from app.auth.token_hash import ADMIN_RESET_TOKEN_PREFIX, hash_token
from src import owned_groups
from src.audit_helpers import client_kind_from_user, log_safe
from src.db import SYSTEM_ADMIN_GROUP
from src.password_policy import PASSWORD_TOO_SHORT_MESSAGE, password_too_short
from src.product_events import emit as product_events
from src.repositories import (
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.request_memo import ensure_request_memo, memoized, prime, request_memo_scope
from src.session_purge import PERMANENT_DELETE_KILL_REASON, PurgeReport, purge_chat_sessions, purge_user
from src.user_identity import normalize_email
from src.user_list import USER_LIST_MAX

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/users", tags=["users"])


def _audit(
    conn: duckdb.DuckDBPyConnection | None, actor_id: str, action: str, target_id: str, params: dict | None = None
) -> None:
    """Audit-log a user-management mutation.

    ``conn`` is ignored — kept for backward-compat signature stability;
    the repo factory picks the right backend per AGNES_DB_URL.
    """
    safe_params = None
    if params:
        safe_params = {}
        for k, v in params.items():
            if isinstance(v, datetime):
                safe_params[k] = v.isoformat()
            else:
                safe_params[k] = v
    # `log_safe` keeps the "never block the endpoint on audit failure" policy
    # while still writing a line to the application log. The bare `pass` this
    # replaces meant a dropped user-management row left no trace anywhere —
    # the trail could lose the record of who invited whom and nothing, not
    # even the logs, would say so.
    log_safe(
        user_id=actor_id,
        action=action,
        resource=f"user:{target_id}",
        params=safe_params,
    )


class CreateUserRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    name: str = Field(min_length=1, max_length=120)
    send_invite: bool = False
    confirm_outside_domain: bool = False


class UpdateUserRequest(BaseModel):
    name: str | None = None
    active: bool | None = None


class SetPasswordRequest(BaseModel):
    password: str


class GroupBrief(BaseModel):
    id: str
    name: str
    is_system: bool = False
    # Same 'system' | 'custom' | 'google_sync' tag as /api/admin/groups —
    # the user list renders membership chips with color-coded backgrounds
    # (Admin yellow, Everyone gray, google_sync green, custom purple) and
    # needs the origin to pick the right swatch.
    origin: str = "custom"
    display_name: str
    directory_name: str | None = None


class UsersSummaryResponse(BaseModel):
    total: int
    allowed_domains: list[str]
    google_synced_group_count: int


class ResetPasswordResponse(BaseModel):
    email: str
    reset_url: str | None = None
    email_sent: bool


class UserResponse(BaseModel):
    id: str
    email: str
    name: str | None
    role: str
    is_admin: bool = False
    is_sso_user: bool = False
    groups: list[GroupBrief] = []
    active: bool = True
    created_at: str | None
    deactivated_at: str | None = None
    invite_url: str | None = None
    invite_email_sent: bool | None = None
    #: Set when the address is outside `auth.allowed_domain`. Advisory, never
    #: a refusal — see `create_user`.
    domain_warning: str | None = None
    # ── Outcome fields (admin People lens). Both answer the question an
    # admin actually has about a row — "does this person get data, and is it
    # reaching them?" — which account plumbing (created/deactivated) cannot.
    #
    # `data_package_count` is the number of DISTINCT data packages reachable
    # through this user's groups. Derived, never stored: the grant graph is
    # the source of truth and a cached count would drift the moment a grant
    # moved. Admin-group members are NOT given a synthetic total here — they
    # reach everything at runtime by god-mode, and inflating the column would
    # hide whether the explicit grants an admin is auditing actually work
    # (the same reason `/users/{id}/effective-access` stopped short-circuiting
    # for admins).
    #
    # `last_pull_at` is the existing `users.last_pull_at` column, stamped by
    # `GET /api/sync/manifest` — every `agnes pull` fetches the manifest even
    # when nothing changed, so it is the honest "did the data reach them"
    # signal, and a browser-driven manifest peek is the only false positive.
    data_package_count: int = 0
    last_pull_at: str | None = None
    merged_into: str | None = None


def _merged_into_many(user_ids: list[str]) -> dict[str, str]:
    from src.repositories import RequiresPostgresBackend, account_merges_repo

    try:
        return account_merges_repo().merged_into_many(user_ids)
    except RequiresPostgresBackend:
        return {}


def _merged_into(user_id: str) -> str | None:
    return _merged_into_many([user_id]).get(user_id)


def _is_merged(user_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, account_merges_repo

    try:
        return account_merges_repo().is_merged(user_id)
    except RequiresPostgresBackend:
        return False


def _resolve_role(u: dict, conn: duckdb.DuckDBPyConnection | None = None) -> str:
    """Derive a label for the response. ``admin`` if the user is in the Admin
    system group, otherwise ``user`` — the legacy 4-value enum collapsed to
    a binary in v12 (admin / non-admin). The DB column ``users.role`` is a
    deprecated artifact; we ignore it."""
    return "admin" if is_user_admin(u["id"]) else "user"


def _group_meta(user_id: str) -> list[dict]:
    members = user_group_members_repo()
    return memoized(
        ("group_meta", user_id),
        lambda: members.list_groups_with_meta_for_user(user_id),
        tables=("user_group",),
        on=members,
    )


def _prime_page(rows: list[dict]) -> None:
    members = user_group_members_repo()
    users = users_repo()
    memberships = members.list_groups_with_meta_for_users([u["id"] for u in rows])
    for u in rows:
        meta = memberships[u["id"]]
        prime(("user_row", u["id"]), u, tables=("users",), on=users)
        prime(("group_meta", u["id"]), meta, tables=("user_group",), on=members)
        prime(("group_ids", u["id"]), {r["group_id"] for r in meta}, tables=("user_group",), on=members)


def _user_groups(account: dict, viewer_super: bool = False) -> list[GroupBrief]:
    from app.api.access import _derive_origin, _display_name, _hidden_from_viewer

    rows = with_listed_super_admin_membership(account, _group_meta(account["id"]))
    briefs = []
    for r in rows:
        if _hidden_from_viewer(r, viewer_super):
            continue
        origin = _derive_origin({"is_system": bool(r["is_system"]), "name": r["name"], "created_by": r["created_by"]})
        briefs.append(
            GroupBrief(
                id=r["group_id"],
                name=r["name"],
                is_system=bool(r["is_system"]),
                origin=origin,
                display_name=_display_name(r),
                directory_name=group_labels.directory_name(r),
            )
        )
    return briefs


def _is_sso_user(user_id: str, conn: duckdb.DuckDBPyConnection | None = None) -> bool:
    """Whether the user is sourced from an external SSO provider.

    Today the only SSO provider is Google Workspace, but the name is kept
    generic so a future provider (Cloudflare Access, Okta, …) can plug into
    the same flag without churning the API surface. The admin UI hides the
    password-reset / set-password / delete affordances when this is True —
    those accounts are managed upstream and editing them here would either
    be no-ops (password) or get reverted on next sync (delete).

    A user counts as SSO-managed if they are a member of any group where:

      1. ``user_groups.created_by = 'system:google-sync'`` — the OAuth
         callback auto-created this group from a Workspace claim, OR
      2. the group is the seeded ``Admin`` system row AND
         ``AGNES_GROUP_ADMIN_EMAIL`` is set (env-mapped to a Workspace
         admin group).

    There was a third case for the seeded ``Everyone`` row under
    ``AGNES_GROUP_EVERYONE_EMAIL``. 0098 converted that mapping into an
    ordinary group whose ``created_by`` is ``'system:google-sync'``, so the
    same users are still detected — through case 1, where they belonged.

    Users with no groups, or only admin-created custom groups, are NOT
    SSO users — local accounts are unaffected.

    Env values are read per-request so operators flipping the mapping
    don't have to restart the process.
    """
    rows = _group_meta(user_id)
    if not rows:
        return False
    from app.auth.group_sources import google_config

    admin_mapped = bool(google_config.active().admin_group)
    for _row in rows:
        name = _row["name"]
        is_system = _row["is_system"]
        created_by = _row["created_by"]
        source = _row["source"]
        if created_by == "system:google-sync":
            # google-sync groups are always SSO-managed regardless of how
            # the individual membership was created — the group itself
            # only exists because of Google sync.
            return True
        # System-group branch (Admin): the group accepts memberships from
        # MULTIPLE sources (system_seed for the seed admin, admin for manual
        # adds, google_sync from the OAuth callback). The group being
        # env-mapped to Workspace tells us SSO is *configured*, but only
        # memberships whose source is 'google_sync' are actually owned by the
        # upstream IdP. system_seed / admin memberships in the same group are
        # local-only and must stay locally manageable. (Devin BUG_0002 on
        # PR #142: without this check, a blanket backfill flips every local
        # user to SSO the moment the mapping is set, locking admins out of
        # password reset / delete on accounts the IdP doesn't actually own.)
        if is_system and name == SYSTEM_ADMIN_GROUP and admin_mapped and source == "google_sync":
            return True
    return False


def _data_package_grants_by_group() -> dict[str, set]:
    """``{group_id: {package_id, …}}`` over live data-package grants.

    Read once per request and passed down, so listing N users costs ONE grant
    query rather than N — the list endpoint is bounded at 10 000 rows and a
    per-row query would make the People page quadratic in the grant table.
    """
    from src.repositories import resource_grants_repo

    out: dict[str, set] = {}
    for g in resource_grants_repo().list_all(resource_type="data_package"):
        out.setdefault(g["group_id"], set()).add(g["resource_id"])
    return out


def _to_response(
    u: dict,
    conn: duckdb.DuckDBPyConnection | None = None,
    invite_url: str | None = None,
    invite_email_sent: bool | None = None,
    pkg_grants: dict | None = None,
    domain_warning: str | None = None,
    viewer_super: bool = False,
    merged_into: str | None = None,
) -> UserResponse:
    groups = _user_groups(u, viewer_super=viewer_super)
    # See UserResponse for why this is derived rather than stored, and why an
    # admin gets their explicit count rather than a synthetic total.
    if pkg_grants is None:
        pkg_grants = _data_package_grants_by_group()
    reachable: set = set()
    for g in groups:
        reachable |= pkg_grants.get(g.id, set())
    return UserResponse(
        domain_warning=domain_warning,
        id=u["id"],
        email=u["email"],
        name=u.get("name"),
        role=_resolve_role(u),
        is_admin=any(g.name == SYSTEM_ADMIN_GROUP for g in groups),
        is_sso_user=_is_sso_user(u["id"]),
        groups=groups,
        active=bool(u.get("active", True)),
        created_at=str(u.get("created_at", "")),
        deactivated_at=str(u["deactivated_at"]) if u.get("deactivated_at") else None,
        invite_url=invite_url,
        invite_email_sent=invite_email_sent,
        data_package_count=len(reachable),
        last_pull_at=str(u["last_pull_at"]) if u.get("last_pull_at") else None,
        merged_into=merged_into,
    )


LINK_NEEDS_SUPER_ADMIN = "link_needs_super_admin"


def _link_withheld(actor: dict, conn: duckdb.DuckDBPyConnection | None = None) -> bool:
    if not super_admin_mode() or is_super_admin_session(actor, conn):
        return False
    from app.auth.providers.password import _has_email_transport

    if not _has_email_transport():
        raise HTTPException(status_code=409, detail=LINK_NEEDS_SUPER_ADMIN)
    return True


OUTSIDE_DOMAIN_NEEDS_CONFIRMATION = "outside_domain_needs_confirmation"


def _sign_in_domains_excluding(email: str) -> list[str]:
    from app.auth.providers import sso
    from app.instance_config import get_allowed_domains

    allowed = list(get_allowed_domains())
    if not allowed or email.rpartition("@")[2] in allowed or sso.sso_forced_for_email(email):
        return []
    return allowed


def _outside_domain_notice(email: str, allowed: list[str]) -> str:
    return (
        f"{email} is outside this instance's sign-in domains "
        f"({', '.join(allowed)}). They will not be able to sign in with "
        f"Google, Microsoft or a magic link — only with a provider that "
        f"does not check the domain."
    )


def _refuse_token_outside_domain(request: Request, email: str, allowed: list[str]) -> None:
    from app.auth.dependencies import non_interactive_credential_kind

    kind = non_interactive_credential_kind(request)
    if kind is not None:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "interactive_session_required",
                "message": (
                    f"{email} is outside this instance's sign-in domains ({', '.join(allowed)}). "
                    f"An account for someone outside them needs an admin's confirmation in the web UI, "
                    f"which {kind} cannot give."
                ),
            },
        )


def _guard_outside_domain(request: Request, email: str, allowed: list[str], confirmed: bool) -> None:
    _refuse_token_outside_domain(request, email, allowed)
    if not confirmed:
        raise HTTPException(
            status_code=409,
            detail={
                "code": OUTSIDE_DOMAIN_NEEDS_CONFIRMATION,
                "message": _outside_domain_notice(email, allowed),
                "allowed_domains": allowed,
            },
        )


def _super_admin_people(search: str | None, active: bool | None, limit: int) -> list[dict]:
    from src.repositories.users import filter_people
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    repo = users_repo()
    members = [repo.get_by_id(m["id"]) for m in list_super_admin_members()]
    people = [u for u in members if u and u.get("kind") != SYSTEM_IDENTITY_KIND]
    people += listed_super_admin_accounts(frozenset(u["id"] for u in people))
    if active is not None:
        people = [u for u in people if bool(u.get("active", True)) == active]
    if search:
        people = filter_people(people, search)
    people.sort(key=lambda u: (u.get("created_at") is not None, u.get("created_at") or 0), reverse=True)
    return people[:limit]


@router.get("", response_model=list[UserResponse], dependencies=[Depends(request_memo_scope)])
def list_users(
    search: str | None = Query(default=None, description="Filter by email or name (case-insensitive)"),
    group_id: str | None = Query(default=None, description="Filter to members of this group"),
    limit: int = Query(default=1000, ge=1, le=USER_LIST_MAX),
    active: bool | None = Query(default=None, description="Only active (true) or only deactivated (false) accounts"),
    user: dict = Depends(require_admin),
):
    """The most recently registered users (``created_at`` DESC), bounded by
    ``limit`` and optionally narrowed by ``search`` / ``group_id``. The
    /admin/users page requests a 10-row window and pushes search +
    group filtering here instead of loading every account to the client.

    There is no offset: a caller that wants every account (``agnes admin
    list-users``, ``agnes setup verify``) asks for the maximum ``limit`` and
    treats a full result as possibly cut."""
    from app.api.access import _hidden_from_viewer

    viewer_super = is_super_admin_session(user)
    group = user_groups_repo().get(group_id) if group_id else None
    if group_id and _hidden_from_viewer(group or {}, viewer_super):
        return []
    if group and is_super_admin_group(group):
        rows = _super_admin_people(search=search, active=active, limit=limit)
    else:
        rows = users_repo().search_recent(limit=limit, search=search, group_id=group_id, active=active)
    with ensure_request_memo():
        _prime_page(rows)
        pkg_grants = _data_package_grants_by_group()
        merged = _merged_into_many([u["id"] for u in rows])
        return [
            _to_response(u, pkg_grants=pkg_grants, viewer_super=viewer_super, merged_into=merged.get(u["id"]))
            for u in rows
        ]


@router.get("/summary", response_model=UsersSummaryResponse)
def users_summary(user: dict = Depends(require_admin)):
    """Headline numbers for the /admin/users page: total accounts, the
    sign-in domains the instance allows, and how many groups the Google
    Workspace sync owns."""
    from app.instance_config import get_allowed_domains

    groups = user_groups_repo().list_all()
    return UsersSummaryResponse(
        total=users_repo().count_all(),
        allowed_domains=list(get_allowed_domains()),
        google_synced_group_count=sum(
            1 for g in groups if str(g.get("created_by") or "").startswith("system:google-sync")
        ),
    )


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: str,
    user: dict = Depends(require_admin),
):
    """Single-user payload used by the /admin/users/{id} detail page header
    and the account-status block. Same shape as the list endpoint, so the
    page can reuse the same response shape."""

    def load() -> UserResponse | None:
        target = users_repo().get_by_id(user_id)
        if not target:
            return None
        return _to_response(target, viewer_super=is_super_admin_session(user), merged_into=_merged_into(user_id))

    response = await run_in_threadpool(load)
    if response is None:
        raise HTTPException(status_code=404, detail="User not found")
    return response


@router.post("", response_model=UserResponse, status_code=201)
async def create_user(
    payload: CreateUserRequest,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    require_visible_display_name(payload.name)
    repo = users_repo()
    # Normalize on write and check for the duplicate case-insensitively: an
    # admin typing "Ada@Example.com" for someone whose OAuth claim is
    # "ada@example.com" would otherwise create the second account rather than
    # be told the first one exists.
    email = normalize_email(payload.email)
    # Shape check after normalization: whitespace-only input collapses to "",
    # and the payload's email is a plain `str` with no validator, so without
    # this an admin could create a row whose identity matches nothing an auth
    # provider will ever resolve. Deliberately minimal — an `@` with something
    # either side, not RFC 5322 — so an internal or dev address still works.
    local, _, domain = email.partition("@")
    if not local or not domain:
        raise HTTPException(status_code=422, detail="A valid email address is required")
    guard_listed_email(email, user, conn)
    if repo.get_by_email_ci(email):
        raise HTTPException(status_code=409, detail="User with this email already exists")
    domain_warning = None
    allowed = _sign_in_domains_excluding(email)
    if allowed:
        _guard_outside_domain(request, email, allowed, payload.confirm_outside_domain)
        domain_warning = _outside_domain_notice(email, allowed)
    import secrets

    from app.auth.provider_registry import sign_in_door_for_email

    link_withheld = payload.send_invite and _link_withheld(user, conn)
    invite_door = sign_in_door_for_email(email) if payload.send_invite else None
    user_id = str(uuid.uuid4())
    repo.create(id=user_id, email=email, name=payload.name)
    # New users are auto-granted the Everyone system group at creation
    # (source='system_seed', issue #748). Unconditional since 0098 — the
    # Workspace mapping that used to suppress it is an ordinary group now.
    # Admin promotion (Admin group) remains an explicit follow-up step (POST
    # /api/admin/users/{id}/memberships with the Admin group_id, or
    # POST /api/admin/groups/{admin_id}/members).
    try:
        from app.auth.group_sync import ensure_everyone_membership

        ensure_everyone_membership(user_id, added_by="api.users:create")
    except Exception:
        logger.exception(
            "ensure_everyone_membership failed for new user %s",
            email,
        )
    from app.auth.provisioning import ensure_default_agent

    ensure_default_agent(user_id)
    _audit(conn, user["id"], "user.create", user_id, {"email": email, "outside_domain": bool(allowed)})
    product_events.record(
        "user.created",
        actor=email,
        object_id=product_events.person_id_for(email),
        client_kind=client_kind_from_user(user),
        source_ref=("user", user_id),
        attrs={"source": "admin"},
    )

    invite_url: str | None = None
    invite_email_sent: bool | None = None
    if payload.send_invite:
        from app.auth.providers.password import (
            build_setup_url,
            build_sign_in_url,
            send_setup_email,
            send_sign_in_invite_email,
        )

        if invite_door:
            sign_in_url = build_sign_in_url(request, "/login")
            invite_url = None if link_withheld else sign_in_url
            invite_email_sent = send_sign_in_invite_email(
                email, sign_in_url, invite_door.label, inviter=user.get("name") or user.get("email")
            )
        else:
            token = secrets.token_urlsafe(32)
            repo.update(
                id=user_id,
                setup_token=hash_token(token),
                setup_token_created=datetime.now(UTC),
            )
            invite_url = None if link_withheld else build_setup_url(request, email, token)
            invite_email_sent = send_setup_email(request, email, token, inviter=user.get("name") or user.get("email"))
        _audit(conn, user["id"], "user.invite", user_id, {"email": email, "email_sent": invite_email_sent})
        product_events.record(
            "user.invited",
            actor=email,
            object_id=product_events.person_id_for(email),
            client_kind=client_kind_from_user(user),
            source_ref=("user", user_id),
            attrs={"email_sent": bool(invite_email_sent)},
        )

    created = repo.get_by_id(user_id)
    return _to_response(
        created,
        conn,
        invite_url=invite_url,
        invite_email_sent=invite_email_sent,
        domain_warning=domain_warning,
        viewer_super=is_super_admin_session(user, conn),
    )


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    payload: UpdateUserRequest,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = users_repo()
    target = repo.get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    target_is_admin = is_user_admin(target["id"], conn)
    merged_into = await run_in_threadpool(_merged_into, target["id"])

    updates: dict = {}
    if payload.name is not None and payload.name != target.get("name"):
        updates["name"] = normalize_display_name(payload.name)

    if payload.active is not None:
        if payload.active and await run_in_threadpool(_is_merged, target["id"]):
            raise HTTPException(
                status_code=409,
                detail={"code": "account_merged", "message": "this account was merged into another account"},
            )
        guard_protected_account(target["id"], user, conn)
        if target["id"] == user["id"] and payload.active is False:
            raise HTTPException(status_code=409, detail="Cannot deactivate yourself")
        if target_is_admin and payload.active is False and repo.count_admins(active_only=True) <= 1:
            raise HTTPException(status_code=409, detail="Cannot deactivate the last active admin")
        if payload.active and not target.get("active", True):
            allowed = _sign_in_domains_excluding(normalize_email(target["email"]))
            if allowed:
                _refuse_token_outside_domain(request, target["email"], allowed)
        updates["active"] = payload.active
        if payload.active is False:
            updates["deactivated_at"] = datetime.now(UTC)
            updates["deactivated_by"] = user["id"]
        else:
            updates["deactivated_at"] = None
            updates["deactivated_by"] = None

    if updates:
        repo.update(id=user_id, **updates)
        audit_action = "user.update"
        if "active" in updates:
            audit_action = "user.activate" if updates["active"] else "user.deactivate"
        _audit(conn, user["id"], audit_action, user_id, {k: v for k, v in updates.items() if k != "deactivated_at"})
        if updates.get("active") is False:
            product_events.record(
                "user.deactivated",
                actor=target,
                object_id=product_events.person_id_for(target["email"]),
                client_kind=client_kind_from_user(user),
                source_ref=("user", user_id),
                attrs={"by_admin": True},
            )
            _reconcile_requester_notices(user_id)
            _cancel_ownership_offers(user_id)
            revoke_account_credentials(user_id)
            _clear_backups(user_id)
            _drop_reader_drafts(user_id)
        if "active" in updates:
            _sync_owned_agent_declines(user_id)
    return _to_response(
        repo.get_by_id(user_id), conn, viewer_super=is_super_admin_session(user, conn), merged_into=merged_into
    )


def _sync_owned_agent_declines(user_id: str) -> None:
    try:
        from app.services.agent_share_notify import sync_owner_declines
        from src.repositories import agents_repo

        for agent in agents_repo().list_for_user(user_id) or []:
            sync_owner_declines(str(agent["id"]))
    except Exception:
        logger.warning("users: could not sync agent decline notices for %s", user_id, exc_info=True)


def _clear_backups(user_id: str) -> None:
    from src.repositories import agent_questions_repo, use_pg

    if not use_pg():
        return
    try:
        agent_ids = agent_questions_repo().clear_backups_of_user(user_id)
    except Exception:
        logger.warning("users: could not clear %s as a backup", user_id, exc_info=True)
        return
    if agent_ids:
        logger.info("users: %s is no longer the backup of %d agents", user_id, len(agent_ids))


def _drop_reader_drafts(user_id: str) -> None:
    from src.repositories import use_pg

    if not use_pg():
        return
    try:
        from src.artifacts.reader_drafts import drop_reader

        drop_reader("u", user_id)
    except Exception:
        logger.warning("users: could not remove the kept form answers of %s", user_id, exc_info=True)


def _pending_offer_ids(user_id: str) -> list[str]:
    try:
        from src.artifacts.ownership_offers import pending_ids_for_user
        from src.data_apps.ownership_offers import pending_ids_for_user as pending_app_offer_ids

        return pending_ids_for_user(user_id) + pending_app_offer_ids(user_id)
    except Exception:
        logger.warning("users: could not list ownership offers of %s", user_id, exc_info=True)
        return []


def _resolve_deleted_offer_notices(offer_ids: list[str]) -> None:
    try:
        from src.artifacts.ownership_offers import resolve_notices_of_deleted
        from src.data_apps.ownership_offers import resolve_notices_of_deleted as resolve_app_offer_notices

        resolve_notices_of_deleted(offer_ids)
        resolve_app_offer_notices(offer_ids)
    except Exception:
        logger.warning("users: could not resolve ownership offer notices", exc_info=True)


def _cancel_ownership_offers(user_id: str) -> None:
    try:
        from src.artifacts.ownership_offers import cancel_for_user
        from src.data_apps.ownership_offers import cancel_for_user as cancel_app_offers_for_user

        cancel_for_user(user_id, "deactivated")
        cancel_app_offers_for_user(user_id, "deactivated")
    except Exception:
        logger.warning("users: could not cancel ownership offers for %s", user_id, exc_info=True)


def _reconcile_requester_notices(user_id: str) -> None:
    from src.artifacts.access_requests import reconcile_open_notices

    reconcile_open_notices(requester_user_id=user_id)


_SSO_LOCKED_DETAIL = (
    "User is managed by an external SSO provider; this operation must be performed in the upstream system"
)


def _purge_user_chat_data(
    conn: duckdb.DuckDBPyConnection,
    request,
    user_email: str,
    *,
    actor_id: str,
    target_user_id: str | None = None,
) -> None:
    """GDPR hard-delete: remove all chat sessions + per-user workdir files.

    Called from ``delete_user(hard=True)``. Non-fatal: each step is wrapped
    individually so a partial failure (e.g. workdir already missing) does not
    abort the audit trail write for steps that did succeed.
    """
    sessions_purged = 0
    files_purged = 0
    chat_ids: list[str] = []

    # 1. Purge chat DB rows (messages first to satisfy FK, then sessions).
    try:
        from app.chat.persistence import ChatRepository

        chat_repo = ChatRepository(conn)
        chat_ids = [s.id for s in chat_repo.list_sessions(user_email, include_archived=True, include_profiled=True)]
        sessions_purged = chat_repo.hard_delete_user_sessions(user_email)
    except Exception:
        logger.exception("GDPR purge: chat_repo.hard_delete_user_sessions failed for %s", user_email)

    report = PurgeReport()
    try:
        if target_user_id:
            report = purge_user(target_user_id, user_email, chat_ids)
        else:
            report = purge_chat_sessions(chat_ids)
    except Exception:
        logger.exception("GDPR purge: session purge failed for %s", user_email)
        report.failed.append("session_purge")

    # 2. Purge per-user workdir from disk (chat workspace + session dirs).
    try:
        from app.chat.persistence import ChatRepository
        from app.chat.workdir import WorkdirManager
        from src.db import _get_data_dir as _ddir_purge

        # Use the live workdir manager from app.state when available; construct
        # a minimal one inline otherwise (e.g. during tests or if chat init
        # was skipped).
        wm = getattr(getattr(request, "app", None), "state", None)
        wm = getattr(wm, "chat_manager", None)
        if wm is not None:
            workdir_mgr = wm._workdir_mgr
        else:
            chat_repo = ChatRepository(conn)
            workdir_mgr = WorkdirManager(
                data_dir=_ddir_purge(),
                repo=chat_repo,
                bundled_template_dir=__import__("pathlib").Path("app/initial_workspace_default"),
                server_url="",
                agnes_version="",
                get_marketplace_sha=lambda: "",
                get_template_status=lambda: None,
            )
        files_purged = workdir_mgr.purge_user(user_email)
    except Exception:
        logger.exception("GDPR purge: workdir_mgr.purge_user failed for %s", user_email)

    # 3. Audit trail entry.
    try:
        _audit(
            conn,
            actor_id,
            "user.hard_delete_chat_data",
            user_email,
            {
                "chat_sessions_purged": sessions_purged,
                "workdir_files_purged": files_purged,
                **report.as_params(),
            },
        )
    except Exception:
        logger.exception("GDPR purge: audit write failed for %s", user_email)


def _reject_if_sso(target_id: str, conn: duckdb.DuckDBPyConnection | None = None) -> None:
    """409 if the target is SSO-managed.

    The admin UI hides the password / delete affordances for SSO users, but
    the UI-only guard is bypassable by anyone who calls /api/users/...
    directly with a valid admin token. This is the server-side enforcement
    that backs the UI: admins cannot reset / set / wipe a Google-Workspace
    account through Agnes — those mutations belong upstream.

    ``conn`` retained only for signature stability — the underlying repo
    factory picks the right backend.
    """
    if _is_sso_user(target_id):
        raise HTTPException(status_code=409, detail=_SSO_LOCKED_DETAIL)


USER_DELETED_REASON = "the person was deleted"


def _disarm_wallet(user_id: str, actor_id: str) -> None:
    from src.repositories import RequiresPostgresBackend, wallet_repo
    from src.wallet.control_audit import ControlAudit

    try:
        repo = wallet_repo()
        for mandate in repo.list_mandates(funding_user_id=user_id, status="active"):
            repo.revoke_mandate(
                mandate["id"],
                actor_id,
                USER_DELETED_REASON,
                audit=ControlAudit(actor_id, "wallet.mandate.revoke", "mandate", USER_DELETED_REASON),
            )
        repo.set_allowance_frozen(
            user_id,
            True,
            actor_id,
            reason=USER_DELETED_REASON,
            audit=ControlAudit(
                actor_id, "wallet.allowance.freeze", "allowance", USER_DELETED_REASON, resource=f"user:{user_id}"
            ),
        )
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("GDPR purge: could not revoke the wallet authority of %s", user_id)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "wallet_disarm_unavailable",
                "message": "this person's spending could not be stopped, so nothing was deleted; retry",
            },
        ) from None


async def stop_user_sessions(
    request,
    conn: duckdb.DuckDBPyConnection | None,
    user_id: str,
    user_email: str,
    *,
    actor_id: str,
    canceller: str,
    kill_reason: str,
    fence_user_runs: bool,
    disarm_wallet: bool = False,
) -> None:
    import asyncio

    from app.api.chat import fence_runs_before_teardown, tear_down_for_purge
    from app.chat.persistence import ChatRepository

    sessions = await asyncio.to_thread(
        lambda: ChatRepository(cast(duckdb.DuckDBPyConnection, conn)).list_sessions(
            user_email, include_archived=True, include_profiled=True
        )
    )
    chat_ids = [s.id for s in sessions]
    await asyncio.to_thread(
        fence_runs_before_teardown, chat_ids, user_id=user_id if fence_user_runs else None, canceller=canceller
    )
    if disarm_wallet:
        await asyncio.to_thread(_disarm_wallet, user_id, actor_id)
    for chat_id in chat_ids:
        torn_down, why = await tear_down_for_purge(request, chat_id, reason=kill_reason)
        if not torn_down:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "session_teardown_failed",
                    "message": "a conversation of this user could not be stopped, so nothing was changed; retry",
                    "session_id": chat_id,
                    "reason": why,
                },
            )


def _owned_content(user_id: str) -> list[str]:
    from src.repositories import RequiresPostgresBackend, artifacts_repo, design_systems_repo

    owned = []
    for repo_factory, singular, plural in (
        (artifacts_repo, "artifact", "artifacts"),
        (design_systems_repo, "design system", "design systems"),
    ):
        try:
            count = repo_factory().count_for_owner(user_id)
        except RequiresPostgresBackend:
            continue
        if count:
            owned.append(f"{count} {singular if count == 1 else plural}")
    return owned


def _owned_content_conflict(owned: list[str]) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail=f"Cannot delete a user who still owns {' and '.join(owned)}; transfer or delete what they own first",
    )


@router.delete("/{user_id}", status_code=204)
async def delete_user(
    user_id: str,
    request: Request,
    hard: bool = False,
    delete_owned_groups: bool = Query(
        False,
        description="Also delete the owned groups this account owns, with their members and grants.",
    ),
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = users_repo()
    target = repo.get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target["id"] == user["id"]:
        raise HTTPException(status_code=409, detail="Cannot delete yourself")
    owned_count = owned_groups.owned_count(target["id"])
    if owned_count and not delete_owned_groups:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "owns_groups",
                "group_count": owned_count,
                "message": (
                    f"This account owns {owned_count} {owned_groups.TERM}"
                    f"{'' if owned_count == 1 else 's'}. Deleting it deletes them too, with their "
                    "members and the table grants on them. Row rules that name these groups stay; remove them. "
                    "Confirm to delete the account and its groups."
                ),
            },
        )
    guard_protected_account(target["id"], user, conn)
    _reject_if_sso(target["id"], conn)
    if is_user_admin(target["id"], conn) and repo.count_admins(active_only=True) <= 1:
        raise HTTPException(status_code=409, detail="Cannot delete the last active admin")
    owned = _owned_content(target["id"])
    if owned:
        raise _owned_content_conflict(owned)
    target_email = target["email"]
    if hard:
        from src.repositories.agent_runs_pg import SESSION_PURGE_CANCELLER

        await stop_user_sessions(
            request,
            conn,
            target["id"],
            target_email,
            actor_id=user["id"],
            canceller=SESSION_PURGE_CANCELLER,
            kill_reason=PERMANENT_DELETE_KILL_REASON,
            fence_user_runs=True,
            disarm_wallet=True,
        )
    if owned_count:
        owned_groups.delete_all_for_owner(target["id"], user["id"])
    offer_ids = _pending_offer_ids(user_id)
    try:
        repo.delete(user_id)
    except sa_exc.IntegrityError:
        owned = _owned_content(target["id"])
        if not owned:
            raise
        raise _owned_content_conflict(owned) from None
    _resolve_deleted_offer_notices(offer_ids)
    await run_in_threadpool(_erase_browser_events, target["id"])
    _audit(conn, user["id"], "user.delete", user_id, {"email": target_email})

    if hard:
        # GDPR hard-delete: purge all chat sessions and per-user workdir
        # files in addition to removing the user row.
        await run_in_threadpool(
            _purge_user_chat_data, conn, request, target_email, actor_id=user["id"], target_user_id=target["id"]
        )


def _erase_browser_events(user_id: str) -> None:
    from src.repositories import RequiresPostgresBackend, web_journeys_repo

    try:
        web_journeys_repo().delete_events_for_user(user_id)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("user delete: browser events of %s could not be erased", user_id)


@router.post("/{user_id}/reset-password", response_model=ResetPasswordResponse)
async def reset_password(
    user_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Generate a reset token and (best-effort) email it to the user."""
    import secrets

    repo = users_repo()
    target = repo.get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    guard_protected_account(target["id"], user, conn)
    guard_listed_email(target["email"], user, conn)
    _reject_if_sso(target["id"], conn)
    link_withheld = _link_withheld(user, conn)
    from app.auth.providers.password import build_reset_url, send_reset_email

    token = f"{ADMIN_RESET_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    repo.issue_admin_reset_token(user_id, hash_token(token), datetime.now(UTC))
    _audit(conn, user["id"], "user.reset_password", user_id, {"email": target["email"]})
    # Dedicated password-reset email/URL — points to /auth/password/reset where the
    # user sets a new password, NOT to the magic-link verify endpoint (which would
    # log them in without prompting for a new password).
    reset_url = None if link_withheld else build_reset_url(request, target["email"], token)
    email_sent = send_reset_email(request, target["email"], token, reset_by=user.get("name") or user.get("email"))
    return ResetPasswordResponse(email=target["email"], reset_url=reset_url, email_sent=email_sent)


@router.post("/{user_id}/set-password", status_code=204)
async def set_password(
    user_id: str,
    payload: SetPasswordRequest,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if password_too_short(payload.password):
        raise HTTPException(status_code=400, detail=PASSWORD_TOO_SHORT_MESSAGE)
    repo = users_repo()
    target = repo.get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    guard_protected_account(target["id"], user, conn)
    guard_listed_email(target["email"], user, conn)
    if super_admin_mode() and target["id"] != user["id"]:
        guard_super_admin_change(user, conn)
    _reject_if_sso(target["id"], conn)
    ph = PasswordHasher()
    # An admin-chosen password is communicated out-of-band, so force the
    # target user to set their own on next sign-in (same policy as seeded
    # passwords — see app/auth/providers/password.py login enforcement).
    repo.update(id=user_id, password_hash=ph.hash(payload.password), must_change_password=True)
    _audit(conn, user["id"], "user.set_password", user_id, {"email": target["email"]})


@router.post("/{user_id}/deactivate", response_model=UserResponse)
async def deactivate_user(
    user_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    return await update_user(
        user_id=user_id,
        payload=UpdateUserRequest(active=False),
        request=request,
        user=user,
        conn=conn,
    )


@router.post("/{user_id}/activate", response_model=UserResponse)
async def activate_user(
    user_id: str,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    return await update_user(
        user_id=user_id,
        payload=UpdateUserRequest(active=True),
        request=request,
        user=user,
        conn=conn,
    )


class IdentityRelinkResponse(BaseModel):
    user_id: str
    identity_removed: bool
    snapshot_dropped: bool


@router.post("/{user_id}/identity-relink", response_model=IdentityRelinkResponse)
def relink_user_identity(user_id: str, user: dict = Depends(require_super_admin)):
    """Remove the user's linked SSO identity and their SharePoint membership snapshot.

    The next SSO sign-in links the identity it asserts. Use it after the SSO tenant changed or
    when a sign-in is refused with `sso_identity_conflict`."""
    from src.repositories import sharepoint_memberships_repo, user_external_identities_repo
    from src.sharepoint_access.readability_cache import publish_invalidation

    target = users_repo().get_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="user_not_found")
    guard_listed_email(target["email"], user)
    removed = bool(user_external_identities_repo().unlink(user_id))
    dropped = bool(sharepoint_memberships_repo().drop_user_snapshot(user_id))
    publish_invalidation()
    log_safe(
        user_id=user["id"],
        action="user.identity_relink",
        resource=f"user:{user_id}",
        params={"identity_removed": removed, "snapshot_dropped": dropped},
    )
    return IdentityRelinkResponse(user_id=user_id, identity_removed=removed, snapshot_dropped=dropped)


class ChangeEmailRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    relink: bool = False
    dry_run: bool = False


class ColumnRewrite(BaseModel):
    before: int
    moved: int
    kept_conflict: int
    kept_invalid: int = Field(
        description="Rows that stayed because moving them would break a check, foreign key or not-null rule."
    )


class EmailChangeResponse(BaseModel):
    user_id: str
    old_email: str
    new_email: str
    rewritten: dict[str, ColumnRewrite]
    orphans_replaced: int
    orphans_adopted: dict[str, int]
    files: dict[str, str]
    relinked: bool
    linked_identity_warning: bool
    dry_run: bool
    replay: bool = Field(
        description="The address was already changed but its file step had not finished: this call only finished "
        "the files step, `files` is what it moved now, `old_email` is the address the files were still under, and "
        "no rows were rewritten."
    )


@router.post("/{user_id}/email", response_model=EmailChangeResponse)
async def change_user_email(
    user_id: str,
    payload: ChangeEmailRequest,
    request: Request,
    user: dict = Depends(require_super_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Change an account's email and move everything keyed by the old address to the new one.

    Stops the person's running conversations first unless `dry_run`. `relink` also removes the account's
    linked SSO identity, group-sync links and SharePoint membership snapshot. Postgres only."""
    import asyncio
    from dataclasses import asdict

    from src.accounts.email_change import EMAIL_CHANGE_KILL_REASON, change_account_email, check_email_change
    from src.accounts.errors import AccountChangeRefused
    from src.repositories.agent_runs_pg import ACCOUNT_EMAIL_CHANGE_CANCELLER

    try:
        target = await asyncio.to_thread(check_email_change, user_id, payload.email)
        if not payload.dry_run:
            await stop_user_sessions(
                request,
                conn,
                user_id,
                target["email"],
                actor_id=user["id"],
                canceller=ACCOUNT_EMAIL_CHANGE_CANCELLER,
                kill_reason=EMAIL_CHANGE_KILL_REASON,
                fence_user_runs=False,
            )
        report = await asyncio.to_thread(
            change_account_email,
            user_id,
            payload.email,
            actor_id=user["id"],
            source="admin",
            relink=payload.relink,
            dry_run=payload.dry_run,
        )
    except AccountChangeRefused as refused:
        raise HTTPException(
            status_code=refused.status, detail={"code": refused.code, "message": refused.message}
        ) from None
    return EmailChangeResponse(**asdict(report))


class AccountMergeRequest(BaseModel):
    merged_user_id: str = Field(min_length=1, max_length=200)
    keep_email: Literal["survivor", "merged"] = "merged"
    dry_run: bool = False


class GroupBrought(BaseModel):
    name: str
    privileged: bool


class AccountMergeResponse(BaseModel):
    survivor_id: str
    merged_id: str
    survivor_email: str
    merged_email: str
    final_email: str
    kept_email: str
    moved: dict[str, ColumnRewrite]
    kept_by_policy: dict[str, str]
    identity_swaps: dict[str, str]
    user_fields: dict[str, str]
    unhandled_json: dict[str, int] = Field(
        description="JSON columns the merge does not rewrite that mention the duplicate's id or an address that goes "
        "away, by `table.column`, with the number of rows, counted just before the merge; these mentions stay. "
        "Columns with a rewrite handler, such as workflow person bindings, are rewritten and not counted. `-1` marks "
        "a column the scan did not check (each column is cut off after 5 seconds, and no column starts once the "
        "next one could end past 60 seconds)."
    )
    access_kept: list[str] = Field(
        description="When the merged account was already deactivated before the merge: the access it held that stays "
        "with it instead of moving, by name (`group <name> (<id>)`, marked `(privileged)` for Admin, Super admin and "
        "any group that grants transcript or audit log access, then per-user grants such as `artifact <id> (<level>)`, "
        "`data app <slug> (<role>)`, `chat channel <id> (<role>)`, `chat session <id> (<role>)`, `workflow approval "
        "<id>`, `workflow task <id>`, `issue <id>`, `workflow deputy <id>`, `spending mandate <id>`, `wallet allowance "
        "<id>`, `metric owner <id>`, `owned group <name> (<id>)`, rights named by its address such as `agent exchange "
        "allow-list of <owner id>`, "
        "`workflow person binding <id>` or `source connection owner <id>`, then its own credentials to outside "
        "systems by type and id, "
        "never their values, such as `source connection credential <key>` or `MCP source secret <id>`). Add any of "
        "them to the surviving account deliberately."
    )
    groups_brought: dict[str, GroupBrought] = Field(
        description="When the merged account is active: the groups its memberships bring to the surviving account "
        "(groups the survivor was not in), keyed by group id, each with its display `name` and `privileged: true` "
        "for Admin, Super admin, or a group that grants transcript or audit log access."
    )
    owned_groups_brought: dict[str, str] = Field(
        description="When the merged account is active: its owned groups (groups whose members their owner manages), "
        "whose ownership moves to the surviving account, keyed by group id, with the group name. "
        "A merged account that was already deactivated keeps its owned groups; they are listed in `access_kept`."
    )
    oauth_tokens_revoked: int = Field(
        description="MCP OAuth access tokens of the merged account issued before its sessions were last revoked "
        "(sign-out, password reset, admin revoke), revoked so the merge does not bring them back."
    )
    deactivated_credentials_revoked: dict[str, int] = Field(
        description="Per table, the credentials of a merged account that was already deactivated before the merge, "
        "ended so they do not come back as the survivor: personal access and agent tokens, MCP OAuth access and "
        "refresh tokens, unused MCP authorization codes and setup tokens are revoked, an unlocked phone PIN is "
        "locked and pending phone enrolments expire; the PIN and the enrolments stay on the deactivated account."
    )
    phone_numbers_released: int = Field(
        description="Phone numbers of a merged account that was already deactivated before the merge, released "
        "instead of moving: the link from each number to that account is deleted, so a call from it is not "
        "recognised as the survivor and the person can enrol and verify it again on the survivor."
    )
    agents_paused: int = Field(
        description="Agents of a merged account that was already deactivated before the merge that moved to the "
        "survivor paused, so their schedules and triggers do not start again by themselves; its default agent is not "
        "paused (see `default_agent_disabled`)."
    )
    default_agent_disabled: dict[str, int] = Field(
        description="Per table, the enabled schedules and inbound triggers of the default agent of a merged account "
        "that was already deactivated before the merge, and of a separate assistant still bound to it, switched off "
        "before they move or merge because a default agent cannot be paused; `agent_trigger_secrets_revoked` counts "
        "the inbound triggers of those agents whose signing secret was revoked, so earlier senders stay refused."
    )
    assistant_merged: dict[str, int] = Field(
        default_factory=dict,
        description="What the merge moved into the survivor's personal assistant (its default agent) from every "
        "assistant it retired, counted per kind and never with content: conversations, notes, schedules and runs, "
        "standing instructions, credentials, follows, `agent_webhooks_disabled`, `agent_keys_revoked`, "
        "`agent_tasks_cancelled`; `binding_dropped` when the survivor kept its own assistant binding, `about_moved` "
        "or `about_kept_as_instruction` for the merged account's About section, `retired` for the agents retired. "
        "A dry run reports what the merge would do. Empty while the `chief_of_staff` switch is off, when the "
        "merge leaves the assistants as they were.",
    )
    assistant_kept: str | None = Field(
        default=None,
        description="The agent that stays the survivor's personal assistant when the merge retired another one; "
        "null when no assistant was retired.",
    )
    assistants_retired: list[str] = Field(
        default_factory=list,
        description="Agents the merge folded into `assistant_kept` and retired, in order: an older separate "
        "personal agent or artifact assistant of either account first, then the merged account's default agent. Their "
        "ids and slugs keep resolving to `assistant_kept`.",
    )
    workflows_paused: int = Field(
        description="Workflows of a merged account that was already deactivated before the merge, paused as they "
        "move (reason `ownership_transfer`, as a hand-over pauses them) so their schedules, triggers and activations "
        "do not run until the new owner resumes them."
    )
    brain_score_people_archived: int = Field(
        default=0,
        description="Brain Score people (`brain_score_personas`) that named the merged account, taken out of their "
        "sets: their expected answers were written for that account's access, so they stay on it; add the original "
        "to those sets again.",
    )
    files_status: str
    files: dict[str, str] = Field(description="What this call's files step did per path; empty when it ran none.")
    duration_ms: dict[str, int] = Field(description="How long each phase this call ran took: `database`, `files`.")
    replay: bool = Field(
        description="The pair was already merged: this call only finished the files step, `files` is what it moved "
        "now, and the row counts in `moved` are those the original merge recorded."
    )
    dry_run: bool


@router.post("/{user_id}/merge", response_model=AccountMergeResponse)
async def merge_user_accounts(
    user_id: str,
    payload: AccountMergeRequest,
    request: Request,
    user: dict = Depends(require_super_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Merge a duplicate account (`merged_user_id`) into this one (the account that survives).

    Everything the duplicate owns moves to this account; the duplicate is deactivated and cannot be
    activated again. `keep_email` picks which address the surviving account ends up with. Unless
    `dry_run`, the duplicate's running conversations are stopped first (and the survivor's too when its
    address changes), and the duplicate's web sessions are revoked. Postgres only."""
    import asyncio
    from dataclasses import asdict

    from src.accounts.email_change import EMAIL_CHANGE_KILL_REASON
    from src.accounts.errors import AccountChangeRefused
    from src.accounts.merge import (
        MERGE_KILL_REASON,
        MergeReport,
        check_merge,
        merge_accounts,
        workflow_versions_rebound,
    )
    from src.audit_helpers import log_safe
    from src.repositories.agent_runs_pg import ACCOUNT_EMAIL_CHANGE_CANCELLER, MERGE_CANCELLER

    try:
        survivor, merged, replay = await asyncio.to_thread(
            check_merge, user_id, payload.merged_user_id, payload.keep_email, actor_id=user["id"]
        )
        if not payload.dry_run and not replay:
            await stop_user_sessions(
                request,
                conn,
                merged["id"],
                merged["email"],
                actor_id=user["id"],
                canceller=MERGE_CANCELLER,
                kill_reason=MERGE_KILL_REASON,
                fence_user_runs=True,
            )
            final_email = survivor["email"] if payload.keep_email == "survivor" else merged["email"]
            if normalize_email(final_email) != normalize_email(survivor["email"]):
                await stop_user_sessions(
                    request,
                    conn,
                    survivor["id"],
                    survivor["email"],
                    actor_id=user["id"],
                    canceller=ACCOUNT_EMAIL_CHANGE_CANCELLER,
                    kill_reason=EMAIL_CHANGE_KILL_REASON,
                    fence_user_runs=False,
                )

        def audit(recorded: MergeReport) -> None:
            log_safe(
                user_id=user["id"],
                action="user.merge",
                resource=f"user:{recorded.survivor_id}",
                params={
                    "survivor_id": recorded.survivor_id,
                    "merged_id": recorded.merged_id,
                    "kept_email": recorded.kept_email,
                    "replay": replay,
                    "dry_run": recorded.dry_run,
                    "rows_moved": sum(result.moved for result in recorded.moved.values()),
                    "rows_kept": sum(result.kept_conflict for result in recorded.moved.values()),
                    "rows_invalid": sum(result.kept_invalid for result in recorded.moved.values()),
                    "workflow_versions_rebound": workflow_versions_rebound(recorded),
                    "access_kept": len(recorded.access_kept),
                    "groups_brought": len(recorded.groups_brought),
                    "owned_groups_brought": len(recorded.owned_groups_brought),
                    "privileged_groups_brought": sum(
                        1 for group in recorded.groups_brought.values() if group["privileged"]
                    ),
                    "oauth_tokens_revoked": recorded.oauth_tokens_revoked,
                    "deactivated_credentials_revoked": sum(recorded.deactivated_credentials_revoked.values()),
                    "phone_numbers_released": recorded.phone_numbers_released,
                    "agents_paused": recorded.agents_paused,
                    "default_agent_disabled": sum(
                        count
                        for table, count in recorded.default_agent_disabled.items()
                        if table != "agent_trigger_secrets_revoked"
                    ),
                    "agent_trigger_secrets_revoked": recorded.default_agent_disabled.get(
                        "agent_trigger_secrets_revoked", 0
                    ),
                    "workflows_paused": recorded.workflows_paused,
                    "brain_score_people_archived": recorded.brain_score_people_archived,
                    "assistant_merged": dict(recorded.assistant_merged),
                    "assistants_retired": list(recorded.assistants_retired),
                },
            )

        report = await asyncio.to_thread(
            merge_accounts,
            user_id,
            payload.merged_user_id,
            keep_email=payload.keep_email,
            actor_id=user["id"],
            dry_run=payload.dry_run,
            on_recorded=audit,
        )
    except AccountChangeRefused as refused:
        raise HTTPException(
            status_code=refused.status, detail={"code": refused.code, "message": refused.message}
        ) from None
    return AccountMergeResponse(**asdict(report))
