"""Self-scoped user endpoints for the /home onboarding flow.

``GET /api/me/onboarding-status`` is the matching read.

POST /api/me/onboarded toggles ``users.onboarded`` for the calling user
and writes an audit_log row distinguishing the trigger source:

- ``agnes_init``       — fired by the CLI's ``agnes init`` final step.
- ``self_acknowledged`` — fired by the on-page "I've already set this up"
  button shown to users who set up locally before /home shipped.
- ``self_unmark``      — fired by the on-page "Mark me as offboarded"
  button (visible once the user is onboarded).

The body's optional ``onboarded`` field defaults to ``True`` for
backward compat with existing ``agnes init`` calls. Pass ``false`` to
flip back — useful when an analyst wipes their workspace and wants the
inline install steps back, or when an operator demos the not-onboarded
view without an SQL UPDATE.

Idempotent — a second call still returns 200 and writes a second audit
row, so duplicate fires are visible without breaking the client. See
origin: docs/brainstorms/home-page-requirements.md §2 + §6.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api._display_name import DISPLAY_NAME_MAX_LEN, normalize_display_name
from app.api.admin_telemetry_ingest import require_quiet_telemetry
from app.auth.dependencies import _get_db, get_current_user, require_person_credential, require_session_token
from app.auth.password_state import can_change_password, has_password
from app.auth.super_admin import is_super_admin_session, super_admin_contacts, super_admin_mode
from src.google_chat.sender import PersonState
from src.repositories import audit_repo, usage_repo, users_repo
from src.request_memo import request_memo_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/me", tags=["me"])


def _google_group_prefix() -> str:
    from app.auth.group_sources import google_config

    return google_config.active().group_prefix


def _external_identity_for(account_id: str) -> dict | None:
    """The caller's linked external identity (design 2026-08-28), best-effort.

    Mirrors ``GET /api/me/external-identity``'s shape so `agnes whoami`'s
    *Linked identity* line and `external_identity` JSON field keep working
    without a second HTTP round-trip (task-7-review I-3) — same live repo
    lookup, deliberately NOT a JWT claim, so link state stays revocable.

    ``None`` when the lookup cannot answer at all: no resolvable account id
    (e.g. an `AgentPrincipal` turn), or the feature is unavailable on this
    instance's backend (`user_external_identities_repo` is Postgres-only,
    A3 — on a frozen DuckDB app-state backend it raises
    `RequiresPostgresBackend`, which must degrade this field, not the whole
    identity answer). ``{"linked": False}`` when the lookup succeeds and
    finds nothing.
    """
    if not account_id:
        return None
    try:
        from src.repositories import user_external_identities_repo

        row = user_external_identities_repo().get_by_user_id(account_id)
    except Exception:  # noqa: BLE001 - identity must answer even when linkage lookup fails
        return None
    if row is None:
        return {"linked": False}
    return {
        "linked": True,
        "provider_type": row["provider_type"],
        "tenant_id": row["tenant_id"],
        "subject": row["subject"],
        "linked_at": row["linked_at"],
        "last_login_at": row["last_login_at"],
    }


@router.get("")
def get_me(
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Who the caller is and what this instance offers them (spec §5.5).

    Composes the session principal, the feature flags the rail template
    already evaluates, and the journey — so a client never has to scrape the
    rail to learn whether Agents or News exist for this account.
    """
    from src.request_memo import request_memo

    with request_memo():
        return _me_payload(request, user)


def _me_payload(request: Request, user: dict) -> dict:
    from app.auth_context import build_auth_context
    from app.instance_config import (
        get_instance_brand,
        get_instance_brand_short,
        get_instance_id,
    )
    from app.services.journey import JOURNEY_STEP_KEYS
    from src.repositories import user_journey_repo
    from src.session_telemetry.upload_only import enabled as telemetry_off_notice

    auth = build_auth_context(user, request=request)
    name = str(user.get("name") or "") if isinstance(user, dict) else ""
    try:
        journey = user_journey_repo().get(auth.account_id)
    except Exception:  # noqa: BLE001 - identity must answer even when the journey read fails
        journey = {}
    # The SAME step list the rail's onboarding card counts against
    # (`app.services.journey.JOURNEY_STEP_KEYS`) — task-7-review C-2: a
    # second, locally-invented step list here disagreed with the rail's own
    # progress ring for the same user (wrong numerator, denominator matched
    # by coincidence). `first_asked` is one of the six counted steps, so
    # "started" collapses to "have any of them fired yet".
    completed = sum(1 for key in JOURNEY_STEP_KEYS if journey.get(key))
    return {
        "account_id": auth.account_id,
        "name": name,
        "first_name": name.split()[0] if name.split() else "",
        "email": auth.email,
        "is_admin": auth.is_admin,
        "person_is_admin": auth.person_is_admin,
        "is_super_admin": is_super_admin_session(user) if super_admin_mode() else auth.is_admin,
        "admin_elevated": auth.admin_elevated,
        "credential": auth.credential,
        "features": {**auth.features, **_rail_capabilities(user)},
        "brand": {"name": get_instance_brand(), "short": get_instance_brand_short()},
        "instance": {"id": get_instance_id(), "web_url": _web_url(request)},
        "journey": {
            "started": completed > 0,
            "completed_steps": completed,
            "total_steps": len(JOURNEY_STEP_KEYS),
        },
        "external_identity": _external_identity_for(auth.account_id),
        "conversations": _conversation_slots(request, auth.email),
        "telemetry": {"required": _telemetry_required(auth.account_id), "off_notice": telemetry_off_notice()},
    }


def _rail_capabilities(user: object) -> dict[str, bool]:
    from app.web.chrome_state import rail_capabilities

    try:
        return rail_capabilities(user if isinstance(user, dict) else None)
    except Exception:
        logger.warning("rail capabilities could not be resolved", exc_info=True)
        return {}


def _telemetry_required(account_id: str) -> bool | None:
    from src.session_telemetry.policy import telemetry_required_for

    try:
        return telemetry_required_for(account_id)
    except Exception:
        logger.warning("telemetry policy lookup failed for %s", account_id, exc_info=True)
        return None


def _conversation_slots(request: Request, user_email: str) -> dict | None:
    from app.chat.config import ChatConfig, concurrency_cap

    state = request.app.state
    manager = getattr(state, "chat_manager", None)
    try:
        if manager is not None:
            return {
                "running": manager.active_count_for_user(user_email),
                "limit": concurrency_cap(manager.config),
            }
        repo = getattr(state, "chat_repo", None)
        config = getattr(state, "chat_config", None) or ChatConfig()
        if repo is None or not config.enabled:
            return None
        from app.chat.manager import count_foreign_lease_sessions

        return {"running": count_foreign_lease_sessions(repo, user_email), "limit": concurrency_cap(config)}
    except Exception:
        logger.warning("conversation slot count failed for %s", user_email, exc_info=True)
        return None


def _web_url(request: Request) -> str:
    """The absolute base URL a client should use to open this instance in a
    browser — never empty (Devin Review on #2529).

    `PUBLIC_URL` / `server.public_url` wins when the operator configured it:
    it is the only value that is right for a surface with no inbound request
    at all (the Slack bot's deep links) and for an instance behind a proxy
    whose public name differs from what any one request reports. When it is
    unset, the caller's OWN request is the next best evidence of how this
    instance is reachable — `app.auth.public_url.public_base_url` is the
    same resolver every other absolute-link surface here uses (pinned
    `AGNES_BASE_URL`/`SERVER_URL` first, then the request's proxy-aware
    origin), so the desktop bootstrapping against a perfectly reachable
    server no longer has to invent a URL from an empty string.
    """
    from app.auth.public_url import public_base_url
    from app.instance_config import get_public_url

    return get_public_url() or public_base_url(request=request)


class OnboardedRequest(BaseModel):
    source: Literal["agnes_init", "self_acknowledged", "self_unmark"] = "agnes_init"
    onboarded: bool = True


class OnboardedResponse(BaseModel):
    status: Literal["ok"]
    onboarded: bool


class SuperAdminContact(BaseModel):
    name: str | None = None
    email: str


class SuperAdminContactsResponse(BaseModel):
    mode: Literal["on", "off"]
    super_admins: list[SuperAdminContact]


@router.get("/super-admins", response_model=SuperAdminContactsResponse)
def get_super_admins(user: dict = Depends(require_person_credential)) -> SuperAdminContactsResponse:
    """Who the super admins are, so a person refused with ``super_admin_required`` knows whom to ask.

    Each super admin's name and email and nothing else: the addresses listed in
    ``access.super_admins`` and the active members of the Super Admin group.
    ``mode`` is ``off`` with an empty list while super admin mode is off. Open
    to any signed-in person with their own session or personal access token;
    an agent, a service account or a chat or MCP credential gets ``403``.
    """
    if not super_admin_mode():
        return SuperAdminContactsResponse(mode="off", super_admins=[])
    return SuperAdminContactsResponse(
        mode="on", super_admins=[SuperAdminContact(**row) for row in super_admin_contacts()]
    )


@router.post("/onboarded", response_model=OnboardedResponse)
def post_onboarded(
    body: OnboardedRequest = OnboardedRequest(),
    user: dict = Depends(get_current_user),
):
    target = bool(body.onboarded)
    users_repo().update(user["id"], onboarded=target)
    audit_repo().log(
        user_id=user["id"],
        action="user_onboarded" if target else "user_offboarded",
        params={"source": body.source},
        result="success",
    )
    return {"status": "ok", "onboarded": target}


class UseAnywhereResponse(BaseModel):
    use_anywhere: bool


@router.post("/journey/use-anywhere", response_model=UseAnywhereResponse)
def post_use_anywhere(user: dict = Depends(get_current_user)) -> UseAnywhereResponse:
    """Record that the caller opened the connect and CLI setup on ``/home``.

    Ticks the onboarding step ``use_anywhere`` (taking the workspace to your tools)
    and retires the chat landing's one-time tools offer. True-only and
    best-effort, like every other journey milestone.
    """
    from app.services.journey import mark_journey

    mark_journey(user.get("id"), use_anywhere=True)
    return UseAnywhereResponse(use_anywhere=True)


class OnboardingStatusResponse(BaseModel):
    onboarded: bool
    last_pull_at: str | None = None


@router.get("/onboarding-status", response_model=OnboardingStatusResponse)
async def get_onboarding_status(user: dict = Depends(get_current_user)):
    """Self-scoped onboarding state — the read half of ``POST /api/me/onboarded``.

    Two clients: the not-yet-onboarded ``/home`` page polls it so the page can
    switch to the installed view the moment ``agnes onboard`` flips the flag
    (no reload by the person), and ``agnes onboarded status`` prints it. A
    pure read: no audit row, no side effect. Any authenticated principal —
    the CLI calls it with a PAT.
    """
    urow = users_repo().get_by_id(user["id"])
    last_pull_at = urow.get("last_pull_at") if urow else None
    return {
        "onboarded": bool(urow.get("onboarded")) if urow else False,
        "last_pull_at": last_pull_at.isoformat() if last_pull_at else None,
    }


class MyTelemetryResponse(BaseModel):
    telemetry_token: bool
    token_minted_at: datetime | None
    last_received_at: datetime | None
    quiet: bool
    quiet_after_hours: int


@router.get("/telemetry", response_model=MyTelemetryResponse, dependencies=[Depends(require_quiet_telemetry)])
def get_my_telemetry(user: dict = Depends(get_current_user)) -> dict:
    """When session telemetry from your account last reached this server (`last_received_at`, `null` when none of your retained sessions carries telemetry) and whether it went quiet: you hold a telemetry token minted more than `quiet_after_hours` ago, a Claude Code or Codex session of yours that ran in that time was uploaded and none of your telemetry arrived in it. Using the CLI, this check included, does not count. `agnes telemetry status` prints it. Answers 404 while the quiet telemetry switch is off."""
    from src.session_telemetry.quiet import reception

    result = reception([user["id"]])
    row = result.rows[0] if result.rows else {}
    return {
        "telemetry_token": row.get("token_minted_at") is not None,
        "token_minted_at": row.get("token_minted_at"),
        "last_received_at": row.get("last_received_at"),
        "quiet": bool(row.get("quiet")),
        "quiet_after_hours": result.quiet_after_hours,
    }


# ---------------------------------------------------------------------------
# POST /api/me/setup-code — one-time code for the "universal setup prompt"
# ---------------------------------------------------------------------------

# The /home "paste this into your agent" flow hands the user a two-line
# prompt: fetch the public GET /llms.txt document, then run
# `agnes onboard --setup-code <CODE>`. That CODE is minted here and
# exchanged for a real PAT through the EXISTING POST /cli/auth/exchange —
# same single-use, sha256-hashed, user-bound store as the browser-loopback
# CLI login (`app/api/cli_auth.py`'s `cli_auth_codes`), just a longer TTL
# (15 min, vs. the loopback flow's ~2 min) since a human has to read the
# code out of a chat message and paste it into an onboard command rather
# than have a listening localhost port catch a redirect instantly. No new
# schema: PG-first ratchet (A3) needs none here since this reuses the
# already-frozen cli_auth_codes store as-is.
_SETUP_CODE_TTL = timedelta(minutes=15)


class SetupCodeResponse(BaseModel):
    code: str
    expires_at: str
    server_url: str


@router.post("/setup-code", response_model=SetupCodeResponse)
async def post_setup_code(
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Mint a one-time setup code for the universal setup prompt (/llms.txt).

    Session-only, like ``POST /auth/tokens`` (``require_session_token``
    rejects PATs, agent PATs, the scheduler secret, and the
    ``X-StorageApi-Token`` service-credential path) — a long-lived
    credential must never be usable to mint a fresh one. Same CSRF posture
    as that endpoint too: no double-submit token, riding the platform-wide
    SameSite=Lax cookie + JSON-body protection (a cross-site form POST can
    neither carry the Lax session cookie nor produce this JSON body).

    The raw code is returned to the caller exactly once and is never
    logged — only its sha256 hash is persisted (mirroring
    ``cli_auth.py``'s own exchange codes), so the audit trail below records
    that a code was minted and its TTL, nothing that could itself be
    replayed.
    """
    from app.api.cli_auth import _create_cli_auth_code

    raw_code = secrets.token_urlsafe(32)
    code_hash = hashlib.sha256(raw_code.encode()).hexdigest()
    _create_cli_auth_code(conn, code_hash, user["id"], user["email"], ttl=_SETUP_CODE_TTL)
    expires_at = datetime.now(UTC) + _SETUP_CODE_TTL
    audit_repo().log(
        user_id=user["id"],
        action="setup_code_minted",
        params={"ttl_seconds": int(_SETUP_CODE_TTL.total_seconds())},
        result="success",
    )
    server_url = str(request.base_url).rstrip("/")
    return SetupCodeResponse(
        code=raw_code,
        expires_at=expires_at.isoformat(),
        server_url=server_url,
    )


# ---------------------------------------------------------------------------
# PATCH /api/me/display-name — self-service display name edit (issue #1036)
# ---------------------------------------------------------------------------


class DisplayNameRequest(BaseModel):
    name: str = Field(
        ...,
        description="New display name (max 120 chars).",
        json_schema_extra={"maxLength": DISPLAY_NAME_MAX_LEN},
    )


class DisplayNameResponse(BaseModel):
    status: Literal["ok"]
    name: str


@router.patch("/display-name", status_code=status.HTTP_200_OK, response_model=DisplayNameResponse)
def patch_display_name(
    body: DisplayNameRequest,
    user: dict = Depends(get_current_user),
):
    """Update the calling user's display name.

    Auth: any authenticated user; the update is scoped to their own row.
    Email stays unchanged — it is the identity key from the auth provider
    and may only change through the provider's own flow.

    Google Workspace sync only sets ``name`` at account *creation* (first
    sign-in), not on subsequent logins or group-sync runs, so a manually-
    set name is never overwritten by the sync process.

    Returns ``{"status": "ok", "name": "<new name>"}`` on success.
    """
    stripped = normalize_display_name(body.name)
    users_repo().update_display_name(user["id"], stripped)
    audit_repo().log(
        user_id=user["id"],
        action="user_display_name_updated",
        params={"name": stripped},
        result="success",
    )
    return {"status": "ok", "name": stripped}


# ---------------------------------------------------------------------------
# Admin elevation consent gate (app/auth/elevation.py)
# ---------------------------------------------------------------------------


class ElevationRequest(BaseModel):
    paused: bool


class ElevationResponse(BaseModel):
    status: Literal["ok"]
    paused: bool


@router.post("/elevation", response_model=ElevationResponse)
def post_elevation(
    body: ElevationRequest,
    response: Response,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Pause or resume the calling admin's own god-mode for this browser.

    Browser-session-scoped by design (a cookie the elevation middleware
    reads; the CLI has no cookie jar), so it deliberately has no CLI/MCP
    sibling. Gated on RAW Admin membership — NOT ``require_admin`` —
    because a paused admin must be able to re-elevate (require_admin
    would 403 them into a locked-out loop). The cookie only ever reduces
    privilege; see ``app/auth/elevation.py``.

    CSRF posture: rides the platform-wide SameSite=Lax + JSON-body
    protection (a cross-site form POST can neither carry the Lax cookie
    nor produce a JSON body). No double-submit token, consistent with the
    rest of ``/api/me`` and the documented platform CSRF posture.
    """
    from app.auth.access import is_user_admin
    from app.auth.elevation import ELEVATED, ELEVATION_COOKIE, PAUSED
    from app.auth.public_url import cookie_secure

    if not isinstance(user, dict) or not is_user_admin(user["id"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")

    value = PAUSED if body.paused else ELEVATED
    response.set_cookie(
        ELEVATION_COOKIE,
        value,
        max_age=30 * 24 * 3600,
        httponly=True,
        secure=cookie_secure(request),
        samesite="lax",
        path="/",
    )
    audit_repo().log(
        user_id=user["id"],
        action="admin_elevation_paused" if body.paused else "admin_elevation_resumed",
        params={},
        result="success",
    )
    return {"status": "ok", "paused": body.paused}


# ---------------------------------------------------------------------------
# GET /api/me/home-stats — backing data for the /home status frame
# ---------------------------------------------------------------------------


_WINDOW_INTERVALS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}


def _username_for_stats(user: dict) -> str:
    """Map a users row to the filesystem username used by the session
    collector and stored in ``usage_session_summary.username``.

    Mirrors ``app.api.admin_user_sessions._username_from_user``: the
    session collector writes JSONL under the OS username of the agent
    process which, for current deployments, equals the email local-part.
    Kept inline here so this endpoint has no cross-module dependency on
    an admin-only helper; if the mapping evolves both copies must update.
    """
    email: str = user.get("email", "") or ""
    return email.split("@")[0] if "@" in email else email


def compute_home_stats(user: dict, window: str = "24h") -> dict:
    """Pure helper that returns the home-stats payload for the given user.

    Shared by the HTTP endpoint and the /home Jinja handler (server-side
    initial render). Unknown windows clamp to ``24h`` so callers never
    need to pre-validate. Returns a dict with ISO-stringified
    ``last_pull_at`` (or None) so the same shape works for both JSON
    serialization and Jinja rendering.

    Routes through ``usage_repo()`` / ``users_repo()`` so the counters are
    correct on either the DuckDB or Postgres state backend.
    """
    delta = _WINDOW_INTERVALS.get(window)
    if delta is None:
        window = "24h"
        delta = _WINDOW_INTERVALS["24h"]

    username = _username_for_stats(user)
    uid = user.get("id") or ""
    since = datetime.now(UTC) - delta

    stats = usage_repo().home_stats(uid, username, since)
    user_row = users_repo().get_by_id(uid) if uid else None
    last_pull_at = user_row.get("last_pull_at") if user_row else None

    input_t = stats["input_tokens"]
    output_t = stats["output_tokens"]
    cache_read = stats["cache_read"]
    cache_creation = stats["cache_creation"]
    return {
        "window": window,
        "last_pull_at": last_pull_at.isoformat() if last_pull_at else None,
        "sessions": stats["sessions"],
        "prompts": stats["prompts"],
        "tokens": {
            "input": input_t,
            "output": output_t,
            "cache_read": cache_read,
            "cache_creation": cache_creation,
            "total": input_t + output_t + cache_read + cache_creation,
        },
        "projects": stats["projects"],
        "projects_covered": stats["projects_covered"],
    }


class HomeStatsTokens(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_creation: int
    total: int


class HomeStatsResponse(BaseModel):
    window: Literal["24h", "7d"]
    last_pull_at: str | None
    sessions: int
    prompts: int
    tokens: HomeStatsTokens
    projects: int
    projects_covered: int


@router.get("/home-stats", response_model=HomeStatsResponse)
def get_home_stats(
    window: str = "24h",
    user: dict = Depends(get_current_user),
):
    """Return the five counters rendered in the /home status frame for
    the calling user, over a 24-hour or 7-day window.

    Missing rows (new user, no telemetry yet) surface as zeros / null
    rather than 404 — the frame still renders cleanly for first-day
    analysts.
    """
    return compute_home_stats(user, window)


@router.get("/external-identity")
async def get_external_identity(user: dict = Depends(get_current_user)):
    """The calling user's linked external identity (design 2026-08-28).

    Live repo lookup, deliberately NOT a JWT claim: link state must stay
    revocable (an admin unlink takes effect on the next call, not after a
    30-day stateless token expires). None of the returned fields is a
    secret — the ``subject`` is the Entra directory object ID the admin
    identities list shows too. Postgres-only feature: on a DuckDB-backed
    instance the repo factory raises ``RequiresPostgresBackend`` and the
    app-wide handler answers the typed 501.
    """
    from src.repositories import user_external_identities_repo

    row = user_external_identities_repo().get_by_user_id(user["id"])
    if row is None:
        return {"linked": False}
    return {
        "linked": True,
        "provider_type": row["provider_type"],
        "tenant_id": row["tenant_id"],
        "subject": row["subject"],
        "linked_at": row["linked_at"],
        "last_login_at": row["last_login_at"],
    }


class SharePointAccessRefreshJob(BaseModel):
    connection_id: str
    job_id: str | None
    deduped: bool


class SharePointAccessRefreshStarted(BaseModel):
    jobs: list[SharePointAccessRefreshJob]


@router.post("/sharepoint-access/membership-refresh", status_code=202, response_model=SharePointAccessRefreshStarted)
def refresh_my_sharepoint_access(user: dict = Depends(get_current_user)):
    """Refresh the calling user's SharePoint membership snapshot now, so a group change in Microsoft Entra ID
    reaches the documents they can read in seconds. Once a minute per person: `429` with
    `retry_after_seconds` otherwise. `409 feature_disabled` when SharePoint is off,
    `409 document_read_model_off` when SharePoint documents are not filtered per person,
    `409 no_linked_entra_identity` without a linked Entra identity, and
    `409 no_sharepoint_connection_for_tenant` when no SharePoint connection reads that tenant."""
    from app.api.admin_sharepoint import _require_sharepoint_enabled
    from app.chat.session_principal_guard import deny_principal
    from src.audit_helpers import log_safe
    from src.sharepoint_access import read_model
    from src.sharepoint_access.membership_refresh import (
        NoLinkedEntraIdentity,
        NoSharePointConnection,
        SelfRefreshTooSoon,
        claim_self_refresh,
        refresh_user_now,
    )

    deny_principal(user)
    _require_sharepoint_enabled()
    if read_model.current() != "document":
        raise HTTPException(status_code=409, detail={"error": "document_read_model_off"})
    try:
        connections, jobs = refresh_user_now(user["id"], claim=lambda: claim_self_refresh(user["id"]))
    except SelfRefreshTooSoon as exc:
        raise HTTPException(
            status_code=429,
            detail={"error": "rate_limited", "retry_after_seconds": exc.retry_after_seconds},
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from None
    except NoLinkedEntraIdentity:
        raise HTTPException(status_code=409, detail={"error": "no_linked_entra_identity"}) from None
    except NoSharePointConnection:
        raise HTTPException(status_code=409, detail={"error": "no_sharepoint_connection_for_tenant"}) from None
    log_safe(
        user_id=user["id"],
        action="sharepoint.membership_refresh_self",
        resource=f"user:{user['id']}",
        params={"connections": connections},
    )
    return {"jobs": jobs}


class MyConnectionSource(BaseModel):
    id: str
    name: str
    transport: str | None = None
    connect_hint: str = ""
    auth_kind: Literal["oauth", "secret"]
    has_secret: bool
    stored: bool
    has_tools: bool
    source_has_tools: bool
    can_act: bool
    updated_at: str | None = None
    expires_at: str | None = None
    display_name: str = ""
    summary: str = ""
    category: str = "Other"
    catalog_slug: str | None = None
    has_icon: bool = False
    can_do: list[str] = Field(default_factory=list)
    cannot_do: str = ""
    example_question: str = ""
    access_level: Literal["view", "change"] | None = None
    attention: Literal["sign_in_again", "setup_incomplete", "no_longer_available"] | None = None
    family: str | None = None
    family_label: str | None = None
    user_count: int | None = None
    popular: bool = False
    offered: bool = True


class MyConnectBanner(BaseModel):
    connected_source: str
    connected_name: str
    connect_error: str
    connect_error_admin_fix_source: str
    retry_source: str


class MySourceCredential(BaseModel):
    connection: str
    label: str
    status: str
    connected: bool
    stored: bool
    required: bool
    display_key: str | None = None
    updated_at: str | None = None
    display_name: str = ""
    summary: str = ""
    category: str = "Data"
    user_count: int | None = None
    popular: bool = False


class MyConnectionsResponse(BaseModel):
    is_admin: bool
    sources: list[MyConnectionSource]
    source_credentials: list[MySourceCredential]
    banner: MyConnectBanner


@router.get("/connections", response_model=MyConnectionsResponse, dependencies=[Depends(request_memo_scope)])
def get_my_connections(
    connected: str = "",
    connect_error: str = "",
    retry: str = "",
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> MyConnectionsResponse:
    """The caller's per-user MCP sources with their connection state, and the
    banner a finished OAuth connect redirect carries (``connected``,
    ``connect_error``, ``retry``). ``connect_error`` is a short code mapped to
    fixed text; ``connected`` is honoured only when the caller holds an OAuth
    connection for that source. ``source_credentials`` lists the caller's own
    data-source accounts (BigQuery) with their connection state."""
    from app.api.source_credentials import apply_source_banner, connection_cards
    from app.auth.access import is_user_admin
    from app.services.connection_popularity import instance_popularity
    from app.services.per_user_connections import connect_banner, connection_statuses

    caller_is_admin = is_user_admin(user["id"], conn)
    popularity = instance_popularity()
    sources = connection_statuses(user, is_admin=caller_is_admin, popularity=popularity)
    source_cards = connection_cards(user, popularity=popularity)
    banner = connect_banner(
        user,
        sources,
        is_admin=caller_is_admin,
        connected=connected,
        connect_error=connect_error,
        retry=retry,
    )
    apply_source_banner(banner, source_cards, connected=connected, connect_error=connect_error)
    return MyConnectionsResponse(
        is_admin=caller_is_admin,
        sources=[MyConnectionSource.model_validate(s) for s in sources],
        source_credentials=[MySourceCredential.model_validate(c) for c in source_cards],
        banner=MyConnectBanner(**banner),
    )


class ProfileMembership(BaseModel):
    id: str
    name: str
    display_name: str
    origin: str
    source: str | None = None
    added_at: datetime | str | None = None
    is_system: bool = False
    description: str | None = None


class ProfileAccount(BaseModel):
    id: str
    email: str
    name: str | None = None
    active: bool | None = None
    created_at: datetime | str | None = None
    has_password: bool = False
    can_change_password: bool = False


class ProfileSessionClaims(BaseModel):
    sub: str | None = None
    email: str | None = None
    typ: str | None = None
    iat: int | None = None
    exp: int | None = None
    jti: str | None = None


class ProfileGroupSync(BaseModel):
    google_sync_count: int = 0
    last_added_at: str | None = None


class ProfileTelegram(BaseModel):
    linked: bool
    bot_username: str | None = None


class ProfileExternalIdentity(BaseModel):
    provider_type: str
    tenant_id: str | None = None
    subject: str
    linked_at: datetime | str | None = None


class ProfileResponse(BaseModel):
    account: ProfileAccount
    memberships: list[ProfileMembership]
    is_admin: bool
    elevation_paused: bool
    voice_enabled: bool
    preferred_language: str | None = None
    artifact_comment_emails: Literal["all", "mentions", "none"] | None = None
    approval_level: Literal["ask", "except_critical", "everything"] | None = None
    approval_level_limit: Literal["ask", "except_critical", "everything"] | None = None
    telegram: ProfileTelegram
    google_chat: PersonState | None = None
    external_identity: ProfileExternalIdentity | None = None
    google_group_prefix: str | None = None
    sharepoint_access_refresh: bool = False
    debug_auth_enabled: bool
    session_claims: ProfileSessionClaims | None = None
    token_fingerprint: str | None = None
    group_sync: ProfileGroupSync


def _profile_external_identity(user_id: str) -> ProfileExternalIdentity | None:
    try:
        from src.repositories import user_external_identities_repo

        row = user_external_identities_repo().get_by_user_id(user_id)
    except Exception:
        return None
    if row is None:
        return None
    return ProfileExternalIdentity(
        provider_type=row["provider_type"],
        tenant_id=row.get("tenant_id"),
        subject=row["subject"],
        linked_at=row.get("linked_at"),
    )


def _profile_language(user_id: str) -> tuple[bool, str | None]:
    try:
        from src.voice.config import voice_config

        enabled = voice_config().enabled
    except Exception:
        return False, None
    if not enabled:
        return False, None
    try:
        from src.repositories import user_preferences_repo

        return True, user_preferences_repo().get_language(str(user_id))
    except Exception:
        return True, None


def _profile_artifact_comment_emails(user_id: str) -> str | None:
    from app.switches import switch_value

    if not switch_value("artifact_comment_emails"):
        return None
    try:
        from src.repositories import user_preferences_repo

        return str(user_preferences_repo().get_artifact_comment_emails(str(user_id)))
    except Exception:
        return None


def _profile_approval_level_limit() -> str | None:
    from app.chat import approval_level

    return approval_level.instance_limit() if approval_level.enabled() else None


def _profile_approval_level(user_id: str) -> str | None:
    from app.switches import switch_value

    if not switch_value("approval_levels"):
        return None
    try:
        from src.repositories import user_preferences_repo

        return str(user_preferences_repo().get_approval_level(str(user_id)))
    except Exception:
        return None


def _profile_google_chat(user_id: str) -> PersonState | None:
    from src.google_chat.sender import status_for

    try:
        return status_for(str(user_id))
    except Exception:
        return None


def _profile_telegram_linked(user_id: str) -> bool:
    from src.repositories import notifications_telegram_repo

    try:
        return bool(notifications_telegram_repo().get_link(user_id))
    except Exception:
        return False


def _bearer_authenticated(request: Request) -> bool:
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    return scheme.lower() == "bearer" and bool(credentials.strip())


@router.get("/profile", response_model=ProfileResponse)
def get_profile(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The calling user's own profile: account, group memberships, admin mode,
    notification links, voice language and session diagnostics.

    Self-scoped read backing the `/settings/profile` page. The session diagnostics
    (decoded claims, token fingerprint) describe the browser session cookie,
    so a PAT caller gets `null` for both.
    """
    import os

    from app.api.access import _derive_origin, _display_name
    from app.api.me_debug import (
        _decoded_claims,
        _last_sync_summary,
        _read_session_token,
        _token_fingerprint,
        is_debug_auth_enabled,
    )
    from app.auth.access import is_user_admin
    from app.auth.elevation import elevation_paused
    from src.repositories import user_group_members_repo
    from src.sharepoint_access.membership_refresh import self_refresh_available

    memberships = []
    for m in user_group_members_repo().list_groups_with_meta_for_user(user["id"]):
        origin = _derive_origin(m)
        memberships.append(
            ProfileMembership(
                id=m["id"],
                name=m["name"],
                display_name=_display_name(m),
                origin=origin,
                source=m.get("source"),
                added_at=m.get("added_at"),
                is_system=bool(m.get("is_system")),
                description=m.get("description"),
            )
        )
    raw_token = None if _bearer_authenticated(request) else _read_session_token(request)
    claims = _decoded_claims(raw_token)
    voice_enabled, preferred_language = _profile_language(user["id"])
    return ProfileResponse(
        account=ProfileAccount(
            id=user["id"],
            email=user["email"],
            name=user.get("name"),
            active=user.get("active"),
            created_at=user.get("created_at"),
            has_password=has_password(user["id"]),
            can_change_password=can_change_password(user["id"]),
        ),
        memberships=memberships,
        is_admin=is_user_admin(user["id"], conn),
        elevation_paused=elevation_paused(user["id"]),
        voice_enabled=voice_enabled,
        preferred_language=preferred_language,
        artifact_comment_emails=_profile_artifact_comment_emails(user["id"]),
        approval_level=_profile_approval_level(user["id"]),
        approval_level_limit=_profile_approval_level_limit(),
        telegram=ProfileTelegram(
            linked=_profile_telegram_linked(user["id"]),
            bot_username=os.environ.get("TELEGRAM_BOT_USERNAME", "").strip() or None,
        ),
        google_chat=_profile_google_chat(user["id"]),
        external_identity=_profile_external_identity(user["id"]),
        google_group_prefix=_google_group_prefix() or None,
        sharepoint_access_refresh=self_refresh_available(user["id"]),
        debug_auth_enabled=is_debug_auth_enabled(),
        session_claims=ProfileSessionClaims.model_validate(claims) if claims else None,
        token_fingerprint=_token_fingerprint(raw_token),
        group_sync=ProfileGroupSync(**_last_sync_summary(user["id"])),
    )
