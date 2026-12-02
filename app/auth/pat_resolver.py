"""Shared token → user resolution.

Both the JSON API (Bearer header / cookie) and the git smart-HTTP endpoint
(HTTP Basic where the password field carries the PAT) need the same chain:

    verify JWT → user exists & active → if typ=pat: still valid in DB →
    best-effort audit & last-used bookkeeping → return user dict.

Extracted from `app.auth.dependencies.get_current_user` so both paths run
identical checks. Returns `(user, reason)`:

  - on success: `(user_dict, None)`
  - on failure: `(None, reason)` where reason is one of the strings below

The reason lets `get_current_user` map to a specific HTTP 401 detail
(`"Account deactivated"`, `"Token revoked"`, ...) while the WSGI git router
can discard it and just treat any non-None reason as unauthenticated.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, TypeGuard

import duckdb
from fastapi import Request

from app.auth.admin_gate import ADMIN_CHANGE_CLAIM, verified_admin_change
from app.auth.jwt import verify_token_with_expiry
from app.auth.scoring_identity import (
    SCORING_CLAIM,
    SCORING_VIA,
    ScoringAuthorityLost,
    binding_from_claims,
    binding_of_session,
    checked_binding,
)

if TYPE_CHECKING:
    from app.auth.session_principal import Principal

logger = logging.getLogger(__name__)

ResolutionReason = Literal[
    "no_token",
    "invalid_token",
    "token_expired",
    "user_not_found",
    "deactivated",
    "pat_unknown",
    "pat_revoked",
    "pat_expired",
    "pat_mismatch",
    "agent_pat_wrong_surface",
    "agent_pat_agent_deleted",
    "agent_owner_deactivated",
    "data_app_owner_deactivated",
    "data_app_viewer_token_expired",
    "agent_paused",
    "task_yielded",
    "pat_scope_forbidden",
    "pat_parent_revoked",
    "pat_parent_expired",
    "session_revoked",
    "wrong_token_type",
    "channel_session_token_required",
    "channel_seat_unknown",
    "channel_turn_unknown",
    "context_epoch_changed",
    "mcp_oauth_token_inactive",
    "channel_capability_not_allowed",
    "channel_turn_not_running",
    "channel_scope_not_shared",
    "channel_sealed",
    "chat_channels_disabled",
    "scoring_authority_lost",
]

# Path prefixes an agent PAT (typ="agent_pat") is allowed to authenticate
# against. Everything else — legacy `/api/*`, `/git/`, `/marketplace.zip`,
# and the `/api/v1/agents` *management* verbs (those use session auth) —
# hard-rejects with "agent_pat_wrong_surface". Tuple (not a set) because it
# is consumed via ``str.startswith(prefixes_tuple)``. Every entry is bounded
# with a trailing `/` so a future sibling path (`/api/v1/agents-admin`, say)
# can never match by accident.
#
# `/api/library` was tried here in a prior round and REMOVED (task-2-rereview
# NEW-1, ruling): an agent PAT (`typ="agent_pat"`) never becomes an
# `AgentPrincipal` — `resolve_token_to_user` only builds one for
# `typ="agent_session"` (the live @delegate turn's own credential, which
# never reaches this allowlist check at all — it is gated on `typ ==
# "agent_pat"` a few lines below). A durable agent PAT resolves through the
# generic user-dict branch and hands back the OWNER's full identity with no
# scope intersection applied — `build_library_model` passes that dict
# straight to `get_accessible_tables`, `readable_semantic_model_rows`, etc.
# (`app/library_model.py`), so admitting it here would read the owner's
# WHOLE Library, not the agent's `selected` scope. Spec principle 3: a
# weaker credential gets a documented SUBSET, never more — and the desktop
# never authenticates `GET /api/library` with an agent PAT in the first
# place. `GET /api/library` with an agent PAT is therefore
# `agent_pat_wrong_surface` (401 — `get_current_user` maps every resolution
# refusal to 401, never 403), same as any other unlisted route.
_AGENT_PAT_ALLOWED_PREFIXES = ("/api/v1/agents/", "/api/v1/sessions/", "/api/v1/jobs/")
_AGENT_PAT_ALLOWED_EXACT = frozenset(
    {
        ("POST", "/api/v1/wallet/purchases"),
        ("GET", "/api/v1/wallet/status"),
        ("GET", "/api/v1/wallet/services"),
        ("POST", "/api/v1/wallet/access"),
        ("GET", "/api/v1/wallet/access"),
    }
)
_AGENT_PAT_ALLOWED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"^/api/v1/wallet/access/[^/]+$")),
    ("PUT", re.compile(r"^/api/v1/wallet/access/[^/]+/sharing$")),
    ("GET", re.compile(r"^/api/v1/wallet/access/[^/]+/usage$")),
    ("POST", re.compile(r"^/api/v1/wallet/access/tools/[^/]+/call$")),
)


def _agent_pat_path_allowed(method: str, path: str) -> bool:
    if path.startswith(_AGENT_PAT_ALLOWED_PREFIXES) or (method, path) in _AGENT_PAT_ALLOWED_EXACT:
        return True
    return any(method == allowed and pattern.fullmatch(path) for allowed, pattern in _AGENT_PAT_ALLOWED_PATTERNS)


# JWT `typ` values that live in `personal_access_tokens` and must run the
# same DB-backed validity chain (revoked/expired/unknown/hash-mismatch +
# last-used bookkeeping) below.
_PAT_LIKE_TYPES = ("pat", "agent_pat")

ADMIN_GATE_CLOSED_CLAIM = "admin_gate_closed"

# Every JWT `typ` this resolver may turn into a caller — an ALLOWLIST, not a
# denylist. The signing key is shared by every token Agnes mints, including
# the artifacts reader host's own (`pubview` viewer cookie, `pubunlock`
# unlock proof, `artdata` live-data token handed to author JavaScript — see
# `src/artifacts/secrets.py`). Before this list existed an unrecognised
# `typ` fell through to the generic user path below, so a reader-host data
# token replayed against `/api/*` authenticated as its reader with that
# reader's FULL authority (admin included) — the artifact, host and query
# restrictions it was minted with simply disappeared. A new token kind that
# must authenticate here is added to this set deliberately; everything else
# is refused before any lookup. `None` is the claim-less chat-runner token
# (`app.auth.access.mint_session_jwt`, `scope="chat"`).
GENERAL_AUTH_TOKEN_TYPES = frozenset(
    {None, "session", "pat", "agent_pat", "agent_session", "data_app_viewer", "channel_session"}
)


def session_revoked(user: dict, issued_at: datetime | float | None) -> bool:
    """Whether a credential issued at ``issued_at`` predates the user's
    ``session_revoked_before`` floor (issue #1676).

    ``issued_at`` is a datetime or epoch SECONDS. The one implementation of
    the rule, shared by the main-origin session check below and the artifacts
    reader host (``app/artifacts/reader_auth.py``), so a logout, a password
    change or an admin "revoke sessions" ends a reader-host session exactly
    when it ends the main one. The column is PG-only (A3); on DuckDB it is
    absent and this is always ``False``.
    """
    revoked_before = user.get("session_revoked_before")
    if revoked_before is None or issued_at is None:
        return False
    if isinstance(revoked_before, str):
        revoked_before = datetime.fromisoformat(revoked_before)
    if revoked_before.tzinfo is None:
        revoked_before = revoked_before.replace(tzinfo=UTC)
    if isinstance(issued_at, datetime):
        issued = issued_at if issued_at.tzinfo else issued_at.replace(tzinfo=UTC)
    else:
        issued = datetime.fromtimestamp(int(issued_at), tz=UTC)
    # `iat` is whole-SECOND precision (PyJWT floors a datetime to int() on
    # encode); `revoked_before` is a DB timestamp with sub-second precision.
    # Floor both to the same granularity before comparing (strict `<`), or a
    # session re-minted in the SAME second as the revoke call — a plain
    # logout-then-log-back-in — would spuriously compare "before" the floored
    # revoke timestamp and get rejected.
    return issued.replace(microsecond=0) < revoked_before.replace(microsecond=0)


# Claim naming the credential a token was minted ON BEHALF OF — set by
# `app.api.data_apps._mint_git_credential` when the mint request itself
# authenticated with a PAT. A minted successor must not outlive its minter:
# revoking a leaked PAT has to revoke what that PAT already produced, or the
# one incident-response move that matters leaves the door open for the
# successor's full TTL. Checked in `resolve_token_to_user` (not at any single
# consuming surface) so every surface that ever accepts such a token inherits
# the binding and no second, drifting copy of the rule can appear.
#
# ABSENT CLAIM MEANS NO PARENT, and is unconstrained — the container clone
# token (`_mint_container_git_token`, minted by the deploy path, not by a
# caller credential), the broker's per-request token (revoked in its own
# `finally`), credentials minted from an interactive session JWT (no
# revocable row to bind to), and every credential minted before this release.
PARENT_TOKEN_ID_CLAIM = "parent_token_id"
ANCESTOR_TOKEN_IDS_CLAIM = "ancestor_token_ids"


def pat_is_expired(record: dict) -> bool:
    """Whether a personal-access-token row has passed its ``expires_at``.

    Extracted so the resolver and every "does this user hold a live token"
    caller ask ONE question. The three normalizations are the reason it is
    worth a function rather than an inline check: ``expires_at`` reaches
    callers as a `datetime` from Postgres and as an ISO string from DuckDB,
    and a stored value can be naive where the comparison is aware. A caller
    that reimplements this gets one of those wrong and silently treats an
    expired token as live — which is what `/library` did, telling a user
    with nothing usable that they were already connected and withholding
    the invitation they needed (Devin Review on #1998).

    ``expires_at`` of ``None`` means "never expires", not "expired".
    """
    exp_at = record.get("expires_at")
    if exp_at is None:
        return False
    if isinstance(exp_at, str):
        exp_at = datetime.fromisoformat(exp_at)
    if exp_at.tzinfo is None:
        exp_at = exp_at.replace(tzinfo=UTC)
    return datetime.now(UTC) > exp_at


def revocable_lineage(payload: Mapping[str, Any]) -> tuple[str, ...]:
    if payload.get("typ") not in _PAT_LIKE_TYPES or not payload.get("jti"):
        return ()
    parent_id = payload.get(PARENT_TOKEN_ID_CLAIM)
    return (payload["jti"], parent_id) if parent_id else (payload["jti"],)


def token_ancestry(payload: Mapping[str, Any]) -> tuple[str, ...] | None:
    ancestors = payload.get(ANCESTOR_TOKEN_IDS_CLAIM, [])
    if not isinstance(ancestors, list) or not all(isinstance(token_id, str) and token_id for token_id in ancestors):
        return None
    parent_id = payload.get(PARENT_TOKEN_ID_CLAIM)
    return (parent_id, *ancestors) if parent_id else tuple(ancestors)


def ancestry_claims(payload: Mapping[str, Any]) -> dict[str, Any]:
    ancestry = token_ancestry(payload)
    return {ANCESTOR_TOKEN_IDS_CLAIM: list(ancestry)} if ancestry else {}


def lineage_claims(payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("typ") not in _PAT_LIKE_TYPES or not payload.get("jti"):
        return {}
    return {PARENT_TOKEN_ID_CLAIM: payload["jti"], **ancestry_claims(payload)}


def lineage_refusal(
    tokens_repo: Any, token_ids: Iterable[str], *, check_expiry: bool = True
) -> ResolutionReason | None:
    for token_id in token_ids:
        row = tokens_repo.get_by_id(token_id)
        if not row or row.get("revoked_at") is not None:
            return "pat_parent_revoked"
        if check_expiry and pat_is_expired(row):
            return "pat_parent_expired"
        if row.get("scopes") is not None and row["scopes"] not in _RESOLVABLE_STORED_PAT_SCOPES:
            return "pat_scope_forbidden"
    return None


SESSION_CLAIM = "parent_session"
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
OAUTH_TOKEN_HASH_CLAIM = "parent_oauth_token_hash"


def credential_anchor_claims(payload: Mapping[str, Any], token: str | None) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    if payload.get("typ") == "session" and payload.get("iat") is not None and payload.get("sub"):
        claims[SESSION_CLAIM] = {"sub": payload["sub"], "iat": int(payload["iat"]), "exp": payload.get("exp")}
    elif SESSION_CLAIM in payload:
        claims[SESSION_CLAIM] = payload[SESSION_CLAIM]
    if payload.get("scope") == "mcp-oauth" and token:
        claims[OAUTH_TOKEN_HASH_CLAIM] = hashlib.sha256(token.encode()).hexdigest()
    elif OAUTH_TOKEN_HASH_CLAIM in payload:
        claims[OAUTH_TOKEN_HASH_CLAIM] = payload[OAUTH_TOKEN_HASH_CLAIM]
    claims.update(ancestry_claims(payload))
    return claims


def _is_storable_text(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def _is_epoch_seconds(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _session_anchor_refusal(
    user: Mapping[str, Any], session: Any, *, check_expiry: bool = True
) -> ResolutionReason | None:
    if not isinstance(session, Mapping):
        return "invalid_token"
    sub, iat, exp = session.get("sub"), session.get("iat"), session.get("exp")
    if not _is_storable_text(sub) or not _is_epoch_seconds(iat) or not _is_epoch_seconds(exp):
        return "invalid_token"
    try:
        issued_at = datetime.fromtimestamp(iat, tz=UTC)
        expires_at = datetime.fromtimestamp(exp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return "invalid_token"
    if sub == user.get("id"):
        session_user: Mapping[str, Any] | None = user
    else:
        from src.repositories import users_repo

        session_user = users_repo().get_by_id(sub)
    if not session_user:
        return "user_not_found"
    if not bool(session_user.get("active", True)):
        return "deactivated"
    if session_revoked(dict(session_user), issued_at):
        return "session_revoked"
    if check_expiry and expires_at <= datetime.now(UTC):
        return "token_expired"
    return None


def credential_anchor_refusal(
    user: Mapping[str, Any], payload: Mapping[str, Any], *, check_expiry: bool = True
) -> ResolutionReason | None:
    if SESSION_CLAIM in payload:
        refusal = _session_anchor_refusal(user, payload[SESSION_CLAIM], check_expiry=check_expiry)
        if refusal:
            return refusal
    if OAUTH_TOKEN_HASH_CLAIM in payload:
        from app.auth.mcp_oauth import access_token_hash_is_live

        oauth_token_hash = payload[OAUTH_TOKEN_HASH_CLAIM]
        if not isinstance(oauth_token_hash, str) or not _SHA256_HEX_RE.fullmatch(oauth_token_hash):
            return "invalid_token"
        if not access_token_hash_is_live(oauth_token_hash, check_expiry=check_expiry):
            return "mcp_oauth_token_inactive"
    return None


def _redacted_exception(exc: Exception) -> Exception:
    return RuntimeError(type(exc).__name__)


def _stash_payload(request: Request | None, payload: dict) -> None:
    """Stash the verified JWT payload on ``request.state.token_payload`` so
    `agent_id_from_request` can read claims off the request without
    re-verifying the JWT.

    Called ONLY on this function's successful-resolution return paths (never
    right after `verify_token` succeeds) — a token that decodes fine but then
    fails a later check (revoked/expired/mismatched/wrong-surface/deleted
    agent) must leave no stashed payload behind. Before this was moved here,
    the stash ran unconditionally right after JWT verification, so a
    revoked/expired/wrong-surface token still left its claims readable by
    `agent_id_from_request` for the rest of the request — including its
    `agent_id`, letting a request whose auth outright failed still resolve
    "which agent" a caller further down the dependency chain might
    mistakenly treat as authenticated.
    """
    if request is not None:
        try:
            request.state.token_payload = payload
        except Exception as exc:
            logger.warning("Could not stash verified token claims", exc_info=_redacted_exception(exc))


# Scope prefix minted by `app.api.data_apps._mint_git_credential` for the
# data-app git-over-HTTP authoring surface. A token carrying this scope must
# never authenticate the JSON API (or any other git-over-HTTP surface, e.g.
# the marketplace's) — only `app/api/data_apps_git.py` may pass
# `allow_data_app_git_scope=True` to accept it. Without this check the
# credential is, in practice, a full-privilege user PAT: nothing else reads
# the `scope` claim, so a sandboxed authoring agent holding it could call any
# non-admin (or admin, if the owner is Admin) REST/MCP endpoint.
DATA_APP_GIT_SCOPE_PREFIX = "data-app-git:"
DIRECTORY_SCIM_SCOPE_PREFIX = "directory-scim:"
TELEMETRY_SCOPE = "telemetry"

# Scope prefix minted by `app.api.data_apps._mint_preview_token` for the
# short-TTL in-chat preview-iframe capability (wave 3C, spec §7 / Q4). Mirrors
# `DATA_APP_GIT_SCOPE_PREFIX` exactly: a token carrying this scope must never
# authenticate the JSON control-plane API (or anything else) — only
# `app/api/data_apps_proxy.py`'s view-only serving path may pass
# `allow_data_app_preview_scope=True` to accept it, and even there the caller
# still pins the scope's `<slug>` to the requested app before treating the
# resolved identity as authorized (a preview token minted for one app must
# never authorize viewing a different one).
DATA_APP_PREVIEW_SCOPE_PREFIX = "data-app-preview:"
DATA_APP_PREVIEW_TOKEN_TTL_S = 1800
_TOKEN_LIFETIME_SLACK_S = 60

# Scope prefix minted by `app.api.data_apps._mint_service_token` for the
# RUNTIME credential a hosted app calls the Agnes API with (`AGNES_TOKEN`).
#
# Unlike its two siblings above, this credential legitimately needs MANY
# endpoints — it is a data client, "exactly like the CLI and MCP surfaces"
# (spec `2026-07-21-data-apps-design.md`) — so a per-surface boolean does not
# fit. It is gated the way agent PATs are instead: a fail-closed path
# allowlist — `_DATA_APP_ALLOWED_EXACT` + `_DATA_APP_ALLOWED_SUBTREES` +
# `_DATA_APP_ALLOWED_PATTERNS` below, applied by `_data_app_path_allowed`.
#
# Note the prefixes do not overlap: `"data-app-git:x".startswith("data-app:")`
# is False (`-` vs `:` at index 8), so a clone credential still falls to its
# own gate above rather than being reclassified as a service token. That is
# load-bearing and pinned by a test.
DATA_APP_SERVICE_SCOPE_PREFIX = "data-app:"

# Scope prefix + `typ` of the per-request VIEWER data token minted by
# `app.auth.data_app_viewer.mint_viewer_data_token` for a hosted app whose
# `data_identity` is `'viewer'`. Resolves to a `DataAppViewerPrincipal`
# (authority = owner ∩ viewer, live) via `resolve_viewer_principal` — never
# to a plain user dict — and is admitted on exactly the service token's data
# surface (`_data_app_path_allowed`). Same non-overlap property as the git
# scope: `"data-app-viewer:x".startswith("data-app:")` is False (`-` vs `:`
# at index 8), so a viewer token never falls into the service-token gate,
# and vice versa. Pinned by a test.
DATA_APP_VIEWER_SCOPE_PREFIX = "data-app-viewer:"
DATA_APP_VIEWER_TYP = "data_app_viewer"
TOKEN_SCOPES_CLAIM = "scopes"
JOB_RUN_CLAIM = "job_run"

_RESOLVABLE_STORED_PAT_SCOPES = frozenset({"general", "bootstrap-analyst", TELEMETRY_SCOPE})


def _stored_scope_refused(record: Mapping[str, Any], user: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
    stored = record.get("scopes")
    if stored is None:
        claim = payload.get("scope") or ""
        if claim.startswith(DATA_APP_PREVIEW_SCOPE_PREFIX):
            if payload.get("exp") is None:
                return True
            lifetime = int(payload.get("exp") or 0) - int(payload.get("iat") or 0)
            return lifetime > DATA_APP_PREVIEW_TOKEN_TTL_S + _TOKEN_LIFETIME_SLACK_S
        if claim.startswith(DATA_APP_SERVICE_SCOPE_PREFIX):
            from src.data_apps.identity import runtime_principal_id
            from src.repositories import data_apps_repo

            app = data_apps_repo().get_by_slug(claim[len(DATA_APP_SERVICE_SCOPE_PREFIX) :])
            return app is None or runtime_principal_id(app) != str(record.get("user_id"))
        if claim != TELEMETRY_SCOPE:
            return False
        stored = claim
    if stored not in _RESOLVABLE_STORED_PAT_SCOPES:
        return True
    if stored == TELEMETRY_SCOPE and record.get("expires_at") is not None:
        from src.service_accounts import is_service_account

        return not is_service_account(user)
    return False


def _job_run_refused(payload: Mapping[str, Any]) -> bool:
    run_id = payload.get(JOB_RUN_CLAIM)
    if run_id is None:
        return False
    scope = str(payload.get("scope") or "")
    if not isinstance(run_id, str) or not scope.startswith(DATA_APP_SERVICE_SCOPE_PREFIX):
        return True
    from src.repositories import RequiresPostgresBackend, data_app_jobs_repo

    try:
        run = data_app_jobs_repo().get_run_by_id(run_id)
    except RequiresPostgresBackend:
        return True
    return run is None or run["status"] != "running" or run["app_slug"] != scope[len(DATA_APP_SERVICE_SCOPE_PREFIX) :]


# The API surface a hosted data app may reach.
#
# Split into exact paths, subtrees, and (below) regex patterns ON PURPOSE.
# One entry per router would be shorter, but it admits every route that
# router will ever grow: an earlier draft of this gate listed a bare
# `/api/query` + `/api/semantic-models` and thereby handed apps
# `POST /api/query/hybrid` (the admin-only BigQuery+local join) and
# `POST /api/semantic-models/apply` (create-or-replace of a semantic model
# by slug, when the owner is an Admin) for free. The allowlist matches
# paths, not handlers, so it cannot tell a read from a write on its own —
# the narrowness has to be written down here, and
# `tests/test_data_app_service_scope.py::test_the_admitted_route_set_is_pinned`
# walks the real route table so a newly-added route under one of these can
# never be admitted silently.
#
# Deliberately absent: `/api/admin/*`; `POST /cli/auth/rescope-surface`
# (admin-gated but PAT-requiring, and it mints a fresh 90-day `surface='all'`
# PAT — the one real credential-laundering path this scope was open to,
# since the service token itself is minted WITHOUT expiry); and the
# `require_session_token` minting routes (`/auth/tokens`,
# `/api/user/cowork-bundle`, `/api/mcp-connect/token`), which already refuse
# any PAT-typed credential regardless of scope. Those last three are covered
# here as defence in depth, not because this gate is what closes them.

# Exact paths — no children admitted.
_DATA_APP_ALLOWED_EXACT = frozenset(
    {
        "/api/query",  # SQL; NOT /api/query/hybrid
        "/api/catalog/tables",
        # Semantic layer, read-only members only. Never `/apply`, and the
        # `{slug}.yaml` document download is left out until an app needs it —
        # a subtree entry here would re-admit `/apply`.
        "/api/semantic-models/context",
        "/api/semantic-models/schema",
        "/api/semantic-models/search",
        "/api/semantic-models/validate-query",
        # v2 — what the `agnes` CLI actually calls. The spec sanctions
        # installing the CLI inside an app, and CLAUDE.md's discovery
        # protocol (`agnes catalog` / `schema` / `describe` / `snapshot
        # create`) is backed entirely by `/api/v2/*`. NOT
        # `/api/v2/metadata-cache/refresh` (admin) or `/api/v2/marketplace/*`.
        "/api/v2/catalog",
        "/api/v2/scan",
        "/api/v2/scan/estimate",
        "/api/v2/metadata-cache/status",
    }
)

# Subtrees — the entry itself and anything below it. Used only where the
# route carries a path parameter, so an exact list is impossible.
_DATA_APP_ALLOWED_SUBTREES = (
    "/api/data",  # /{table_id}/download, /{table_id}/check-access
    "/api/catalog/profile",  # /{table_name}, /{table_name}/refresh
    "/api/catalog/metrics",  # /{metric_path:path}
    "/api/metrics",  # bare + /{metric_id:path}
    "/api/glossary",  # bare + /search + /{glossary_id:path}
    "/api/v2/schema",  # /{table_id}
    "/api/v2/sample",  # /{table_id}
)

# Patterns — for a resource nested two path-parameters deep, which the
# subtree mechanism above cannot express (a subtree only anchors ONE
# parameter, at its own tail). Used by the hosted app's own data-table CRUD
# surface: `/api/data-apps/{slug}/tables`, `/api/data-apps/{slug}/tables/
# {table}`, and `/api/data-apps/{slug}/tables/{table}/rows`. Matched with
# anchored `re.match(...)` + a trailing `$`, never `startswith` — a bare
# `/api/data-apps` subtree entry is exactly the mistake `/api/query/hybrid`
# made above: it would re-admit `/api/data-apps/{slug}` itself, `/deploy`,
# `/compact-tables`, `/secrets`, and anything nested below `/rows`. The `$`
# anchor is what keeps the match from swallowing those. `[^/]+` matches a
# concrete slug/table at runtime as well as the literal `{slug}`/`{table}`
# template segments the route table itself uses (the pinned-route test below
# feeds those literal strings straight from `shared_app.routes`, it does not
# expand them). The slug embedded in the path is NOT checked against the
# token's own `data-app:<slug>` scope here — the caller can name any app's
# tables in the path, so pinning "this token's slug == this path's slug" is
# the route handler's job, not this gate's.
_DATA_APP_ALLOWED_PATTERNS = (
    re.compile(r"^/api/data-apps/[^/]+/tables(?:/[^/]+(?:/rows)?)?$"),
    re.compile(r"^/api/data-apps/[^/]+/files(?:/.+)?$"),
    re.compile(r"^/api/data-apps/[^/]+/notifications/[^/]+$"),
)


def _data_app_path_allowed(path: str) -> bool:
    """Is `path` on the hosted-app data surface?

    Subtrees match exact-or-child: plain `startswith` would let
    `/api/queryevil` ride in on `/api/query` and `/api/data-apps` on
    `/api/data`.
    """
    if path in _DATA_APP_ALLOWED_EXACT:
        return True
    if any(path == p or path.startswith(p + "/") for p in _DATA_APP_ALLOWED_SUBTREES):
        return True
    return any(p.match(path) for p in _DATA_APP_ALLOWED_PATTERNS)


def _client_ip(request: Request | None) -> str | None:
    """See app/auth/dependencies._client_ip — same trusted-hop model (F9)."""
    from app.auth.client_ip import trusted_client_ip

    return trusted_client_ip(request)


def _carry_reader_session(user: dict[str, Any], payload: dict[str, Any]) -> None:
    from app.auth.session_binding import CARRIED_SESSION_CLAIM

    claim = payload.get("chat_session_id") or payload.get(CARRIED_SESSION_CLAIM)
    if claim:
        user["reader_session_id"] = str(claim)


def _pat_record_refusal(record: Mapping[str, Any], token_digest: str) -> ResolutionReason | None:
    stored_hash = record.get("token_hash")
    if stored_hash and token_digest != stored_hash:
        return "pat_mismatch"
    if record.get("revoked_at") is not None:
        return "pat_revoked"
    return None


def _expired_token_refusal(payload: dict, token_digest: str) -> ResolutionReason:
    from src.repositories import access_token_repo, users_repo

    typ = payload.get("typ")
    if typ == DATA_APP_VIEWER_TYP:
        return "data_app_viewer_token_expired"
    if typ not in _PAT_LIKE_TYPES and typ != "session":
        return "token_expired"

    tokens_repo = access_token_repo() if typ in _PAT_LIKE_TYPES else None
    if tokens_repo is not None:
        record = tokens_repo.get_by_id(payload.get("jti", ""))
        if not record:
            return "pat_unknown"
        record_refusal = _pat_record_refusal(record, token_digest)
        if record_refusal:
            return record_refusal

    user = users_repo().get_by_id(payload.get("sub", ""))
    if not user:
        return "user_not_found"
    if not bool(user.get("active", True)):
        return "deactivated"

    if tokens_repo is None:
        if payload.get("scope") == "mcp-oauth":
            return "mcp_oauth_token_inactive"
        return "session_revoked" if session_revoked(user, payload.get("iat")) else "token_expired"

    ancestry = token_ancestry(payload)
    if ancestry is None:
        return "invalid_token"
    return (
        lineage_refusal(tokens_repo, ancestry, check_expiry=False)
        or credential_anchor_refusal(user, payload, check_expiry=False)
        or "pat_expired"
    )


def resolve_token_to_user(
    conn: duckdb.DuckDBPyConnection | None,
    token: str,
    request: Request | None = None,
    *,
    allow_data_app_git_scope: bool = False,
    allow_data_app_preview_scope: bool = False,
    allow_telemetry_scope: bool = False,
    allow_directory_scim_scope: bool = False,
) -> tuple[dict[str, Any] | Principal | None, str | None]:
    """Validate a bearer token and return (user_dict, None) on success.

    On failure returns `(None, reason)` — the reason identifies which check
    failed so callers can map to a specific HTTP 401 detail. Side effects
    (last_used_at update, first-use-from-new-ip audit) are best-effort and
    never block authentication.

    ``conn`` is retained for signature stability — repositories are looked
    up via the factory in ``src.repositories`` (DuckDB or Postgres per
    ``AGNES_DB_URL``), so this argument is ignored.

    ``allow_data_app_git_scope`` gates whether a token carrying the
    ``data-app-git:<slug>`` scope (minted by
    ``app.api.data_apps._mint_git_credential``) is accepted. Every caller
    defaults to ``False`` (fail closed) except ``app/api/data_apps_git.py``,
    the one surface that credential is meant to authenticate.

    ``allow_data_app_preview_scope`` is the same fail-closed gate for a
    ``data-app-preview:<slug>`` scope (minted by
    ``app.api.data_apps._mint_preview_token``) — only
    ``app/api/data_apps_proxy.py``'s view-only serving path passes
    ``True``. Both scope checks reject their own prefix independently, so a
    caller that (mistakenly) allows one never accepts the other.

    The third data-app scope, ``data-app:<slug>`` (the runtime service token
    minted by ``app.api.data_apps._mint_service_token``), has no boolean
    because it is not confined to one surface — it is a data client. It is
    gated instead by the ``_DATA_APP_ALLOWED_EXACT`` /
    ``_DATA_APP_ALLOWED_SUBTREES`` path allowlist, so there is no parameter
    to pass: every caller gets the same enforcement.
    """
    if not token:
        return None, "no_token"

    payload, expired = verify_token_with_expiry(token)
    if not payload:
        return None, "invalid_token"
    return resolve_verified_claims(
        payload,
        token_digest=hashlib.sha256(token.encode() if isinstance(token, str) else token).hexdigest(),
        token=token,
        expired=expired,
        request=request,
        allow_data_app_git_scope=allow_data_app_git_scope,
        allow_data_app_preview_scope=allow_data_app_preview_scope,
        allow_telemetry_scope=allow_telemetry_scope,
        allow_directory_scim_scope=allow_directory_scim_scope,
    )


def resolve_verified_claims(
    payload: dict[str, Any],
    *,
    token_digest: str,
    token: str | None = None,
    expired: bool = False,
    request: Request | None = None,
    allow_data_app_git_scope: bool = False,
    allow_data_app_preview_scope: bool = False,
    allow_telemetry_scope: bool = False,
    allow_directory_scim_scope: bool = False,
    replay: bool = False,
) -> tuple[dict[str, Any] | Principal | None, str | None]:
    if replay:
        import time as _time

        exp = payload.get("exp")
        if exp is None:
            if payload.get("typ") not in _PAT_LIKE_TYPES:
                return None, "invalid_token"
        else:
            try:
                expired = int(exp) <= _time.time()
            except (TypeError, ValueError):
                return None, "invalid_token"
    typ = payload.get("typ")
    if typ is not None and not isinstance(typ, str):
        return None, "invalid_token"
    if typ not in GENERAL_AUTH_TOKEN_TYPES:
        return None, "wrong_token_type"
    if expired:
        return None, _expired_token_refusal(payload, token_digest)

    if SCORING_CLAIM in payload and typ not in (None, "session"):
        return None, "invalid_token"

    if ADMIN_CHANGE_CLAIM in payload:
        mark = verified_admin_change(request, payload, bound=True)
        if mark is None or mark.get("approved") is not True or mark.get("id") != payload.get(ADMIN_CHANGE_CLAIM):
            return None, "invalid_token"

    scope = payload.get("scope") or ""
    if scope.startswith(DATA_APP_GIT_SCOPE_PREFIX) and not allow_data_app_git_scope:
        return None, "pat_scope_forbidden"
    if scope.startswith(DATA_APP_PREVIEW_SCOPE_PREFIX) and not allow_data_app_preview_scope:
        return None, "pat_scope_forbidden"
    if scope.startswith(DIRECTORY_SCIM_SCOPE_PREFIX) and not allow_directory_scim_scope:
        return None, "pat_scope_forbidden"
    if scope == TELEMETRY_SCOPE and not allow_telemetry_scope:
        return None, "pat_scope_forbidden"

    token_scopes = payload.get(TOKEN_SCOPES_CLAIM)
    if scope.startswith(DATA_APP_SERVICE_SCOPE_PREFIX) and token_scopes is None:
        # Callers that omit `request` fall through to path="" — which matches
        # no prefix, so the service token is fail-closed rejected there, the
        # same way an agent PAT is (see `_AGENT_PAT_ALLOWED_PREFIXES` below).
        # Today that means MCP-over-HTTP and the git smart-HTTP surfaces; a
        # hosted app is a REST client by design.
        path = request.url.path if request is not None else ""
        if not _data_app_path_allowed(path):
            # Log the refused path: this failure is otherwise invisible from
            # the outside — the container stays healthy and the app renders,
            # only its API calls 401 — so an operator needs to see WHICH
            # endpoint the app was refused, not just that something broke.
            logger.warning(
                "data-app service token refused off-surface: scope=%s path=%s",
                scope,
                path or "<no-request>",
            )
            return None, "pat_scope_forbidden"

    if token_scopes is not None:
        from app.auth.token_scopes import admits

        path = request.url.path if request is not None else ""
        method = getattr(request, "method", "") if request is not None else ""
        if not isinstance(token_scopes, list) or not admits(token_scopes, method, path):
            logger.warning(
                "scoped token refused off-scope: scopes=%s method=%s path=%s",
                token_scopes,
                method or "<no-request>",
                path or "<no-request>",
            )
            return None, "pat_scope_forbidden"

    if payload.get("typ") == "agent_pat":
        # Callers that omit `request` (git smart-HTTP in
        # app/marketplace_server/git_router.py, MCP HTTP in
        # app/api/mcp_http.py — neither has a natural `Request` object to
        # pass through their auth path) fall through to path="" here, which
        # never matches `_AGENT_PAT_ALLOWED_PREFIXES` — an agent PAT is
        # fail-closed rejected on those surfaces by design, not by accident.
        path = request.url.path if request is not None else ""
        method = getattr(request, "method", "") if request is not None else ""
        if not _agent_pat_path_allowed(method, path):
            return None, "agent_pat_wrong_surface"

    if payload.get("typ") == DATA_APP_VIEWER_TYP or scope.startswith(DATA_APP_VIEWER_SCOPE_PREFIX):
        # A hosted data app querying AS ITS VIEWER. This branch ALWAYS
        # returns: falling through to the generic user path below would hand
        # back the viewer's FULL user dict — every grant they hold, admin bit
        # included — to owner-authored code, which is precisely the
        # escalation the restricted principal exists to prevent. Either
        # signal alone (the `typ` or the scope prefix) is enough to land here;
        # `resolve_viewer_principal` then requires both, fail-closed.
        from app.auth.data_app_viewer import resolve_viewer_principal

        viewer_principal, viewer_reason = resolve_viewer_principal(payload, request)
        if viewer_principal is None:
            return None, viewer_reason or "invalid_token"
        _stash_payload(request, payload)
        return viewer_principal, None

    chat_session_id = payload.get("chat_session_id")
    channel_session = None

    if typ == "channel_session":
        from src.chat_channels.capabilities import CAPABILITY_REFUSAL_CODE, channel_capability_allowed
        from src.chat_channels.rules import build_channel_principal

        path = request.url.path if request is not None else ""
        method = getattr(request, "method", "") if request is not None else ""
        if not channel_capability_allowed(method, path):
            return None, CAPABILITY_REFUSAL_CODE
        session_id = payload.get("chat_session_id")
        turn_id = payload.get("channel_turn_id")
        attempt = payload.get("channel_attempt")
        if not session_id or not turn_id or not isinstance(attempt, int):
            return None, "invalid_token"
        channel_principal, channel_reason = build_channel_principal(session_id, turn_id, attempt)
        if channel_principal is None:
            return None, channel_reason or "invalid_token"
        if _minted_before_merge(payload, [*channel_principal.member_user_ids, channel_principal.actor_user_id]):
            return None, "invalid_token"
        from app.auth.run_identity import session_agent_is_paused

        if session_agent_is_paused(session_id):
            return None, "agent_paused"
        _stash_payload(request, payload)
        return channel_principal, None

    if typ == "agent_session" or chat_session_id:
        from src.repositories import chat_session_repo

        if typ == "agent_session":
            # V1d: session -> agent_id -> agent row -> owner -> AgentPrincipal.
            # Fail closed on every missing link — a token that decodes fine
            # but names a session/agent/owner that no longer resolves must
            # never fall through to the owner-identity path below.
            from app.auth.session_principal import AgentPrincipal
            from src.agent_action_policy import is_action_mode_session
            from src.agent_scope_intersection import resolve_caller_authority
            from src.repositories import agents_repo, users_repo

            if not chat_session_id:
                return None, "invalid_token"
            session = chat_session_repo().get_session(chat_session_id)
            if session is None:
                return None, "invalid_token"
            if binding_of_session(session) is not None:
                return None, "scoring_authority_lost"
            agent_id = getattr(session, "agent_id", None)
            if not agent_id:
                return None, "invalid_token"
            from src.agents_managed import is_managed
            from src.source_access.channel_reach import is_channel_session

            if is_managed(agent_id):
                from src.workflows.agent_claims import managed_session_refusal

                if managed_session_refusal(session) is not None:
                    return None, "invalid_token"
                agent = agents_repo().get_by_id(agent_id, include_managed=True)
            else:
                agent = agents_repo().get_by_id(agent_id)
            if not agent or agent.get("deleted_at") is not None:
                return None, "invalid_token"
            owner = users_repo().get_by_id(agent.get("owner_user_id") or "")
            if not owner:
                return None, "invalid_token"
            if not bool(owner.get("active", True)):
                return None, "agent_owner_deactivated"
            from app.auth.run_identity import agent_is_paused

            if agent_is_paused(agent_id):
                return None, "agent_paused"
            from app.auth.run_identity import session_run_is_yielded

            if session_run_is_yielded(chat_session_id):
                return None, "task_yielded"
            # C2.3 caller binding: WHO is actually driving this turn — the
            # owner when they run their own agent, a different user when the
            # agent was shared to them. The JWT itself carries no identity
            # (`mint_agent_session_jwt`'s "no baked-in authority" contract —
            # synthetic `sub`, empty `email`), so this is NOT read off
            # `payload`: it is looked up from `session.user_email`, the
            # value `ChatManager.create_session` stored server-side from the
            # AUTHENTICATED caller at session-creation time. A client cannot
            # forge this by shaping the token or any request field — the only
            # way to change it is to actually authenticate as someone else
            # and create a new session, which is exactly the intended
            # boundary. Fails closed like every other link above: a session
            # naming an email that no longer resolves to a user must not
            # silently fall back to the owner identity.
            caller = users_repo().get_by_email(session.user_email)
            if not caller:
                return None, "invalid_token"
            if not bool(caller.get("active", True)):
                return None, "deactivated"
            if _minted_before_merge(payload, [owner["id"], caller["id"]]):
                return None, "invalid_token"
            agent_principal = AgentPrincipal(
                session_id=chat_session_id,
                agent_id=agent_id,
                owner_user_id=owner["id"],
                owner_email=owner["email"],
                intersection=_channel_narrowed(session, resolve_caller_authority(agent_id, caller["id"])),
                caller_user_id=caller["id"],
                caller_email=caller["email"],
                action_mode=is_action_mode_session(session),
                channel_answer=is_channel_session(session),
            )
            _stash_payload(request, payload)
            return agent_principal, None

        session = chat_session_repo().get_session(chat_session_id)
        from src.source_access.channel_reach import CHANNEL_SESSION_CLAIM, is_channel_session

        if session is None and payload.get(CHANNEL_SESSION_CLAIM) is True:
            return None, "invalid_token"
        if SCORING_CLAIM not in payload and session is not None and binding_of_session(session) is not None:
            return None, "scoring_authority_lost"
        channel_session = session if is_channel_session(session) else None
        if session is not None and getattr(session, "channel_thread_id", None):
            return None, "channel_session_token_required"
        if session is not None and getattr(session, "agent_id", None):
            from app.auth.run_identity import agent_is_paused

            if agent_is_paused(session.agent_id):
                return None, "agent_paused"
            from app.auth.run_identity import session_run_is_yielded

            if session_run_is_yielded(chat_session_id):
                return None, "task_yielded"

    from src.repositories import access_token_repo, users_repo

    user = users_repo().get_by_id(payload.get("sub", ""))
    if not user:
        return None, "user_not_found"
    if not bool(user.get("active", True)):
        user = _merge_survivor(user, payload, token) or user
    if not bool(user.get("active", True)):
        return None, "deactivated"
    if chat_session_id and _minted_before_merge(payload, [user["id"]]):
        return None, "invalid_token"

    if SCORING_CLAIM in payload:
        return _resolve_scoring(payload, user, request)

    if channel_session is not None:
        from src.source_access.channel_reach import channel_principal

        if str(user.get("email") or "").lower() != str(channel_session.user_email or "").lower():
            return None, "invalid_token"
        narrowed_principal = channel_principal(channel_session, user)
        if narrowed_principal is None:
            return None, "invalid_token"
        _stash_payload(request, payload)
        return narrowed_principal, None

    if payload.get("typ") not in _PAT_LIKE_TYPES:
        # v106 follow-up: session-JWT-backed AGENT surfaces get the stack
        # data-read surface, mirroring the PAT default minted by `agnes
        # init` / mcp_connect. Three mint sites tag themselves via the
        # `scope` claim: the per-user chat runner (`mint_session_jwt`,
        # scope="chat" — the web-chat sandbox), the brokered solo-chat
        # replay identity (`app/api/broker.py::_mint_identity_jwt`, also
        # scope="chat" — same narrowing, deliberately), and the MCP
        # streamable-HTTP OAuth transport (`app.auth.mcp_oauth`,
        # scope="mcp-oauth" — Claude Desktop / claude.ai connectors).
        # Browser session JWTs carry no scope claim → no key → surface
        # 'all' → /admin and the web UI are untouched. Non-admins are
        # unaffected either way (the surface only gates the admin
        # short-circuit in src/rbac.py).
        if payload.get("scope") in ("chat", "mcp-oauth"):
            user["credential_surface"] = "stack"
        if payload.get(ADMIN_GATE_CLOSED_CLAIM) is True:
            from app.auth.admin_gate import chat_admin_reads_open

            if verified_admin_change(request, payload, bound=True) is None and not chat_admin_reads_open(
                payload, getattr(request, "method", "") if request is not None else ""
            ):
                user["admin_gate_closed"] = True
        if payload.get("scope") == "mcp-oauth":
            from app.auth.mcp_oauth import issued_access_token, issued_access_token_digest_is_live

            if token is not None and issued_access_token(token) is None:
                return None, "mcp_oauth_token_inactive"
            if token is None and not issued_access_token_digest_is_live(token_digest):
                return None, "mcp_oauth_token_inactive"
            # F0 audit-context (Task 1): stamp so
            # src.audit_helpers.client_kind_from_user classifies every
            # request authenticated by an MCP-OAuth connector token (Claude
            # Desktop / claude.ai, minted by
            # app.auth.mcp_oauth.AgnesMCPOAuthProvider's exchange_* methods)
            # as client_kind='mcp', not 'web'.
            user["token_type"] = "mcp_oauth"

        # Issue #1676: server-side session revocation. `session_revoked_before`
        # (PG-only column — A3 ratchet, see
        # migrations/versions/0082_session_revoked_before.py) is a
        # per-user timestamp floor: a `typ="session"` token whose `iat`
        # predates it is refused here even though its signature and `exp`
        # are both still fine. `POST /auth/logout` bumps it to "now" via
        # `users_repo().revoke_sessions(...)`, so a captured cookie stops
        # working the moment the owner logs out instead of staying valid for
        # the rest of its 30-day `exp`.
        #
        # Rides the `user` row already loaded above for the `active` check on
        # EVERY authenticated request — no additional query. On a DuckDB-
        # backed instance the column doesn't exist (frozen post-A3 schema),
        # so `session_revoked_before` is simply absent from the dict and this
        # never fires there (documented trade-off, not a silent gap — see
        # CHANGELOG.md).
        if payload.get("typ") == "session" and session_revoked(user, payload.get("iat")):
            return None, "session_revoked"

        user.setdefault("credential_surface", "all")
        _carry_reader_session(user, payload)
        if not replay:
            _schedule_group_resync(user)
        _stash_payload(request, payload)
        return user, None

    # PAT / agent PAT: extra DB-backed validation (revoked/expired/unknown/hash).
    # Agent PATs live in the same `personal_access_tokens` table with
    # `agent_id` set, so this chain — including revocation and expiry — is
    # identical for both token kinds.
    tokens_repo = access_token_repo()
    record = tokens_repo.get_by_id(payload.get("jti", ""))
    if not record:
        return None, "pat_unknown"
    record_refusal = _pat_record_refusal(record, token_digest)
    if record_refusal:
        return None, record_refusal

    # Minted-successor binding. A token carrying `parent_token_id` is only as
    # alive as the credential that minted it — so revoking that credential
    # revokes this one too, with no sweep to run and nothing to remember.
    # A parent row that has vanished outright counts as revoked (fail closed):
    # the alternative is a successor that outlives a hard-deleted PAT.
    ancestry = token_ancestry(payload)
    if ancestry is None:
        return None, "invalid_token"
    parent_refusal = lineage_refusal(tokens_repo, ancestry, check_expiry=scope != TELEMETRY_SCOPE)
    if parent_refusal:
        return None, parent_refusal
    anchor_refusal = credential_anchor_refusal(user, payload)
    if anchor_refusal:
        return None, anchor_refusal

    if pat_is_expired(record):
        return None, "pat_expired"
    if _stored_scope_refused(record, user, payload) or _job_run_refused(payload):
        return None, "pat_scope_forbidden"

    # Defense-in-depth (agent delete): `DELETE /api/v1/agents/{id}` soft-
    # deletes the agent row and then revokes its PATs as two separate,
    # non-atomic calls (see app/api/agents_admin.py::delete_agent). If the
    # revoke call fails after the soft-delete already committed, the token
    # row above would still look perfectly valid — so an agent PAT gets an
    # independent liveness check straight against the `agents` table by the
    # JWT's `agent_id` claim, not just the token row. Checked here (not
    # earlier) so a wrong-surface agent PAT still gets
    # "agent_pat_wrong_surface" first, matching the existing reason
    # ordering.
    if payload.get("typ") == "agent_pat":
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(payload.get("agent_id", ""))
        if not agent or agent.get("deleted_at") is not None:
            return None, "agent_pat_agent_deleted"
        from app.auth.run_identity import agent_is_paused

        if agent_is_paused(agent["id"]):
            return None, "agent_paused"

    # First-use-from-new-IP audit entry (#12 acceptance criterion).
    # Only emit when the IP changes on a *subsequent* use — the very
    # first use of a token is not surprising and doesn't need an entry.
    current_ip = _client_ip(request)
    previous_ip = record.get("last_used_ip")
    already_used = record.get("last_used_at") is not None
    if already_used and current_ip and current_ip != previous_ip:
        try:
            from src.repositories import audit_repo

            audit_repo().log(
                user_id=user["id"],
                action="token.first_use_new_ip",
                resource=f"token:{payload['jti']}",
                params={"ip": current_ip, "previous_ip": previous_ip},
            )
        except Exception as exc:
            logger.warning("Could not audit PAT use from a new IP", exc_info=_redacted_exception(exc))

    if not replay:
        try:
            if already_used and current_ip and current_ip == previous_ip:
                tokens_repo.mark_repeat_use(payload["jti"], ip=current_ip)
            else:
                tokens_repo.mark_used(payload["jti"], ip=current_ip)
        except Exception as exc:
            logger.warning("Could not record PAT use", exc_info=_redacted_exception(exc))

    # v106: credential data-read surface. Stashed on the user dict so the
    # RBAC primitives (src/rbac.py get_accessible_tables/can_access_table)
    # can narrow an ADMIN's read surface to their stack when the token was
    # minted with surface='stack'. The rule is "non-PAT credential ⇒ all":
    # session JWTs, the scheduler shared-secret, and local-dev bypass never
    # reach this branch and therefore never carry the key — and a missing
    # key reads as 'all' at every consumer, so their behavior is unchanged.
    # Legacy PATs are backfilled to 'all' by the v106 migration; the
    # `or "all"` below is belt-and-braces for a NULL that slipped through.
    user["credential_surface"] = record.get("surface") or "all"

    user["pat_kind"] = payload.get("typ")
    user["pat_scope"] = scope
    if token_scopes:
        user["token_scopes"] = list(token_scopes)
    if payload.get(JOB_RUN_CLAIM):
        user["job_run_id"] = str(payload[JOB_RUN_CLAIM])
    _carry_reader_session(user, payload)

    if payload.get("typ") != "agent_pat" and not replay:
        _schedule_group_resync(user)
    _stash_payload(request, payload)
    return user, None


def _resolve_scoring(
    payload: dict[str, Any], user: dict[str, Any], request: Request | None
) -> tuple[dict[str, Any] | None, ResolutionReason | None]:
    from src.repositories import chat_session_repo
    from src.source_access.principal import with_read_actor

    claims_binding = binding_from_claims(payload)
    session_id = payload.get("chat_session_id")
    if payload.get("scope") != "chat" or not isinstance(session_id, str) or not session_id or claims_binding is None:
        return None, "invalid_token"
    try:
        binding = checked_binding(chat_session_repo().get_session(session_id), claims_binding)
    except ScoringAuthorityLost:
        return None, "scoring_authority_lost"
    if str(user.get("id")) != binding.acting_user_id:
        return None, "invalid_token"
    persona = with_read_actor(user, actor_user_id=binding.initiator_user_id, via=SCORING_VIA)
    persona["credential_surface"] = "stack"
    persona["admin_gate_closed"] = True
    _carry_reader_session(persona, payload)
    _stash_payload(request, payload)
    return persona, None


def _merge_survivor(merged: dict, payload: Mapping[str, Any], token: str | None) -> dict | None:
    typ = payload.get("typ")
    oauth = typ == "session" and payload.get("scope") == "mcp-oauth"
    if typ not in _PAT_LIKE_TYPES and not oauth:
        return None
    from src.repositories import RequiresPostgresBackend, account_merges_repo, users_repo

    try:
        survivor_id = account_merges_repo().merged_into(merged["id"])
    except RequiresPostgresBackend:
        return None
    if not survivor_id:
        return None
    if oauth:
        if token is None:
            return None
        holder = _oauth_token_holder(token)
    else:
        holder = _moved_token_holder(payload)
    if holder != survivor_id:
        return None
    return users_repo().get_by_id(survivor_id)


def _minted_before_merge(payload: Mapping[str, Any], user_ids: list[str]) -> bool:
    from src.repositories import RequiresPostgresBackend, account_merges_repo

    try:
        merged_at = account_merges_repo().last_merged_into(user_ids)
    except RequiresPostgresBackend:
        return False
    if merged_at is None:
        return False
    from app.auth.jwt import ISSUED_AT_MICROS_CLAIM

    micros = payload.get(ISSUED_AT_MICROS_CLAIM)
    if isinstance(micros, int) and not isinstance(micros, bool):
        return micros < int(merged_at.timestamp() * 1_000_000)
    issued = payload.get("iat")
    if isinstance(issued, bool) or not isinstance(issued, (int, float)):
        return True
    return int(issued) <= int(merged_at.timestamp())


def _oauth_token_holder(token: str) -> str | None:
    from app.auth.mcp_oauth import issued_access_token

    access = issued_access_token(token)
    return access.subject if access is not None else None


def _moved_token_holder(payload: Mapping[str, Any]) -> str | None:
    from src.repositories import access_token_repo, agents_repo

    record = access_token_repo().get_by_id(payload.get("jti", ""))
    if not record:
        return None
    agent_id = payload.get("agent_id") if payload.get("typ") == "agent_pat" else None
    if (record.get("agent_id") or None) != (agent_id or None):
        return None
    if agent_id:
        agent = agents_repo().get_by_id(agent_id)
        if not agent or agent.get("owner_user_id") != record.get("user_id"):
            return None
    return record.get("user_id")


def _channel_narrowed(session, intersection):
    from src.source_access.channel_reach import is_channel_session, narrow_to_channel

    if not is_channel_session(session):
        return intersection
    return narrow_to_channel(dict(intersection))


def _schedule_group_resync(user: dict) -> None:
    """Keep a human caller's Google Workspace groups fresh.

    Every human credential that resolves to a user row — web session cookie,
    PAT, CLI, MCP bearer — passes through ``resolve_token_to_user``, so this is
    the one seam. Schedules a background resync when the user's last attempt
    is older than 15 minutes (``app/auth/group_resync.py``); does no I/O on the
    request thread, and the request proceeds on the current snapshot. Agent
    PATs and the restricted principals returned above never get here.
    """
    try:
        from app.auth.group_resync import schedule_if_stale

        schedule_if_stale(user)
    except Exception:
        logger.debug("google group resync scheduling failed", exc_info=True)


def agent_id_from_request(request: Request | None) -> str | None:
    """agent_id claim of the presented agent PAT, or None for other creds.

    Reads the JWT payload stashed on ``request.state.token_payload`` by
    ``resolve_token_to_user`` — no re-verification. For Task 8/9 callers that
    need to know which agent is bound to the current request.

    Caller contract: only meaningful after ``get_current_user`` (or an
    equivalent that runs ``resolve_token_to_user`` against this same
    ``request``) has already succeeded for the current request. This helper
    performs no verification of its own — it trusts whatever was stashed
    earlier in the request lifecycle and returns ``None`` (never raises) if
    nothing was stashed, e.g. because auth hasn't run yet or failed.
    """
    payload = getattr(request.state, "token_payload", None) if request is not None else None
    return payload.get("agent_id") if payload and payload.get("typ") == "agent_pat" else None
