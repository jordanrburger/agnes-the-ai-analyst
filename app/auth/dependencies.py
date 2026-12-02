"""FastAPI auth dependencies — current user resolution.

Authorization helpers (require_admin, require_resource_access) live in
``app.auth.access`` to avoid a circular import — they need ``get_current_user``
from this module and ``_get_db``, which both come from here.
"""

import json
import logging
import os
from typing import Any

import duckdb
from fastapi import Depends, Header, HTTPException, Request, status

from app.auth.jwt import verify_token, verify_token_allow_expired
from src.auth_error_literals import AUTH_DETAIL_BY_REASON, MISSING_AUTH_HEADER_DETAIL
from src.db import get_system_db

logger = logging.getLogger(__name__)

# Default dev user used when LOCAL_DEV_MODE=1. Seeded at startup by app/main.py.
LOCAL_DEV_DEFAULT_EMAIL = "dev@localhost"

# Single-slot cache for the parsed LOCAL_DEV_GROUPS value, keyed by the raw env
# string. Avoids re-parsing JSON on every authenticated request without the
# surprise of test isolation issues — when the env changes (typical in tests),
# the key changes and the cache transparently re-parses.
_LOCAL_DEV_GROUPS_CACHE: tuple[str, list[dict]] | None = None

# Map pat_resolver.ResolutionReason → HTTP 401 `detail` string. Preserves the
# specific user-facing messages that existed before the pat_resolver refactor
# (Account deactivated, Token revoked, ...) so tests and admin UX that grep
# for these phrases keep working. Canonical definition lives in
# `src/auth_error_literals.py` — `cli/auth_errors.py` derives its
# `credential_expired` vs `credential_rejected` split from the SAME dict
# (task-9 re-review New-2), so a reword here propagates there automatically
# instead of silently diverging from a second, CLI-side copy.
_AUTH_DETAIL_BY_REASON = AUTH_DETAIL_BY_REASON


def bearer_token(authorization: str) -> str | None:
    if authorization[:7].lower() != "bearer ":
        return None
    return authorization[7:] or None


def auth_detail_for_reason(reason: str | None) -> str:
    """Human 401 ``detail`` for a ``pat_resolver.ResolutionReason``.

    The public accessor for the vocabulary above, so a non-REST surface that
    rejects a credential can say the same thing the REST surface says instead
    of inventing a second wording. Used by the MCP SSE transport's
    ``_AuthMiddleware`` (``app/api/mcp_http.py``), which used to collapse every
    rejection — and its own internal errors — into one fixed
    "Not authenticated".

    An unknown or absent reason falls back to the deliberately vague "Invalid
    or expired token".
    """
    return _AUTH_DETAIL_BY_REASON.get(reason or "", "Invalid or expired token")


class CredentialRefusal(HTTPException):
    def __init__(self, reason: str) -> None:
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=auth_detail_for_reason(reason))
        self.reason = reason


# X-StorageApi-Token header rejections → 401 detail. Reasons come from
# app.auth.keboola_header.resolve_header_user.
_KEBOOLA_HEADER_DETAIL = {
    "keboola_user_unknown": "No account exists for this Keboola identity — sign in via the web login first",
    "not_master_token": "Only a master (admin) Storage API token can authenticate",
    "no_admin_identity": "The verified token carries no admin identity",
    "project_mismatch": "The token belongs to a different Keboola project than this instance",
    "role_forbidden": "This Keboola project role is not permitted on this instance",
    "deactivated": "Account deactivated",
    "invalid_token": "Invalid or expired token",
    "verify_failed": "Could not verify the token against the Keboola stack",
    "not_configured": "Keboola token authentication is not configured",
    # Transient-failure reasons ("rate_limited" is special-cased to 429 before
    # this map): the .get() fallback says "Invalid or expired token", which
    # would tell a caller hitting an outage to rotate a good credential
    # (Devin Review on PR #1288). Both must read as retryable.
    "keboola_verify_error": "Token verification failed unexpectedly — this is a server-side problem, retry later",
    "keboola_lookup_error": "The token verified but the account lookup failed — this is a server-side problem, retry later",
}


def is_local_dev_mode() -> bool:
    """True when LOCAL_DEV_MODE=1 — unsafe for production, bypasses auth."""
    return os.environ.get("LOCAL_DEV_MODE", "").lower() in ("1", "true", "yes")


def get_local_dev_email() -> str:
    """Email of the auto-logged-in dev user. Configurable via LOCAL_DEV_USER_EMAIL."""
    return os.environ.get("LOCAL_DEV_USER_EMAIL", LOCAL_DEV_DEFAULT_EMAIL)


def get_local_dev_groups() -> list[dict]:
    """Mock Google Workspace groups for the dev user when LOCAL_DEV_MODE is on.

    Reads ``LOCAL_DEV_GROUPS`` as a JSON array of objects matching the shape
    produced by ``_fetch_google_groups`` — ``[{"id": "...", "name": "..."}]``.
    Items must have a non-empty ``id``; ``name`` defaults to ``id`` when
    omitted. Extra fields are preserved verbatim so future group attributes
    (roles, labels, …) can be mocked without touching this parser.

    Returns ``[]`` on missing/empty/malformed input — dev mock must never
    break the dev flow. Malformed input is logged at WARNING.

    Cached single-slot: re-parses only when the raw env-var value changes.
    """
    global _LOCAL_DEV_GROUPS_CACHE
    raw = os.environ.get("LOCAL_DEV_GROUPS", "").strip()
    if _LOCAL_DEV_GROUPS_CACHE is not None and _LOCAL_DEV_GROUPS_CACHE[0] == raw:
        return _LOCAL_DEV_GROUPS_CACHE[1]
    result = _parse_local_dev_groups(raw)
    _LOCAL_DEV_GROUPS_CACHE = (raw, result)
    return result


def _parse_local_dev_groups(raw: str) -> list[dict]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.warning("LOCAL_DEV_GROUPS is not valid JSON, ignoring: %s", e)
        return []
    if not isinstance(parsed, list):
        logger.warning(
            "LOCAL_DEV_GROUPS must be a JSON array, got %s — ignoring",
            type(parsed).__name__,
        )
        return []
    out: list[dict] = []
    for item in parsed:
        if not isinstance(item, dict) or not item.get("id"):
            logger.warning(
                "LOCAL_DEV_GROUPS item must be an object with 'id', skipping: %r",
                item,
            )
            continue
        # Don't mutate the parsed input — keeps the parser pure so the cache
        # value stays a fresh list on each rebuild.
        out.append({**item, "name": item.get("name") or item["id"]})
    return out


def _get_db():
    # On a Postgres instance the system state lives in PG, not the system
    # DuckDB — opening it here would create a stale ``state/system.duckdb`` file
    # (and is a hard error once ``get_system_db()`` enforces the invariant).
    # Yield ``None``: every consumer of this dependency routes its state reads
    # through the repository factory under ``use_pg()``, so the conn is
    # vestigial on Postgres.
    from src.repositories import use_pg

    if use_pg():
        yield None
        return
    conn = get_system_db()
    try:
        yield conn
    finally:
        conn.close()


def _client_ip(request: Request | None) -> str | None:
    """Return the request's client IP (security audit F9).

    Delegates to :func:`app.auth.client_ip.trusted_client_ip`, which trusts only
    the ``AGNES_TRUSTED_PROXY_HOPS`` rightmost X-Forwarded-For hops rather than
    the fully client-controllable leftmost hop. Value is stored in
    personal_access_tokens.last_used_ip and audit_log entries — informational
    only, never authorization.
    """
    from app.auth.client_ip import trusted_client_ip

    return trusted_client_ip(request)


def _get_local_dev_user(conn: duckdb.DuckDBPyConnection | None = None) -> dict | None:
    """Return the seeded dev user when LOCAL_DEV_MODE is on, else None.

    ``conn`` retained for signature compat; ignored — uses the factory.

    The mode check is IN THE BODY, not left to the caller. It used to be only
    in the docstring: the function looked the configured address up and
    returned whatever it found, so on a deployment that happens to hold an
    account at ``get_local_dev_email()`` it answered with a real principal
    regardless of the mode. That was survivable while every caller sat inside
    an ``if is_local_dev_mode():`` block, but since the view-as work
    (``app/auth/view_as.py``) this function's answer decides whether a ticket
    with no verifiable session behind it is accepted — so the guard belongs
    where it cannot be forgotten. All three existing callers already gate on
    the mode, which makes this a no-op for them and closes the gap for the
    next one.
    """
    if not is_local_dev_mode():
        return None

    from src.repositories import users_repo

    # Folded AND stripped: startup seeds this account through normalize_email,
    # which does both, while `get_by_email_ci` folds case in SQL but does not
    # trim. A configured address carrying a stray leading/trailing space would
    # therefore be seeded as `dev@local` and read as `" dev@local "`, and dev
    # auto-login would silently stop working. Same trim-before-the-read fix as
    # `agnes admin break-glass grant-admin`.
    from src.user_identity import normalize_email

    user = users_repo().get_by_email_ci(normalize_email(get_local_dev_email()))
    if not user:
        logger.error(
            "LOCAL_DEV_MODE is on but dev user %s is not seeded; expected app startup to seed it",
            get_local_dev_email(),
        )
    return user


def _stash_chat_session_id_from_token(request: Request | None, token: str) -> None:
    """Decode ``token`` and, if it carries ``scope=chat`` plus a
    ``chat_session_id`` claim, stash that claim on ``request.state``.

    Called from ``get_current_user`` after the bearer is validated. The
    per-session BigQuery scan budget in ``app/api/query.py`` reads
    ``request.state.chat_session_id`` to charge the right bucket; without
    this stash, the chat-side budget would silently never accumulate even
    though ``mint_session_jwt`` already embeds the claim. Non-chat tokens
    (regular session/PAT) leave ``request.state`` untouched.
    """
    if request is None:
        return
    try:
        from app.auth.jwt import verify_token as _verify

        payload = _verify(token) or {}
    except Exception:
        return
    if payload.get("scope") != "chat":
        return
    session_id = payload.get("chat_session_id")
    if not session_id:
        return
    try:
        request.state.chat_session_id = session_id
    except Exception:
        pass


def _stash_dev_bearer_session(request: Request | None, authorization: str | None) -> None:
    token = bearer_token(authorization) if authorization else None
    if request is None or not token:
        return
    try:
        payload = verify_token(token) or {}
    except Exception:
        return
    session_id = payload.get("chat_session_id")
    if isinstance(session_id, str) and session_id:
        request.state.chat_session_id = session_id


def _stash_user(request: Request | None, user: dict) -> dict:
    """Park the resolved user on ``request.state.user``.

    Read by response-phase middleware (e.g. the unhandled-exception handler
    and the 500 handler) so they can identify the actor without re-running
    the auth dependency. Tolerant of ``None`` requests (background paths
    that call this helper from non-HTTP contexts).

    Also the single funnel every dict-shaped authenticated user passes
    through on its way out of ``get_current_user`` (local-dev, the scheduler
    shared secret, the X-StorageApi-Token header path, and the normal
    Authorization/cookie token path all return through here) — so this is
    "the shared get_current_user return path" the F0 audit-context contract
    means by "stamp audit identity after user resolution, one place, every
    authenticated request" (a restricted principal — AgentPrincipal — returns directly from ``get_current_user`` without
    going through here, since it's a frozen dataclass this function's
    ``request.state.user = user`` assignment would reject anyway).
    """
    # Tell the elevation gate whose pause this request carries: the
    # middleware stamps the flag before authentication and cannot know the
    # caller, and can_access is also asked about OTHER users (Devin Review
    # on #1146).
    try:
        from app.auth.elevation import set_caller_for_request

        set_caller_for_request(str(user.get("id")) if user else None)
    except Exception:
        pass
    try:
        from src.audit_context import auto_client_kind, set_audit_identity, set_client_kind
        from src.audit_helpers import client_kind_from_user, identity_for_audit

        set_audit_identity(*identity_for_audit(user))
        # Never downgrade an already-stamped non-web kind (mcp/slack/
        # telegram/...) — a surface-specific stamp made before auth ran
        # (e.g. an MCP session's own context setup) must survive the
        # generic web/cli/scheduler classification below.
        if auto_client_kind() in (None, "web"):
            kind = client_kind_from_user(user)
            if kind == "cli" and request is not None and request.headers.get("x-agnes-client") == "mcp":
                kind = "mcp"
            set_client_kind(kind)
    except Exception:
        pass
    if request is not None:
        try:
            request.state.user = user
        except Exception:
            pass
    return user


def get_current_user(
    request: Request = None,
    authorization: str | None = Header(None),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Extract and validate JWT from Authorization header or cookie. Returns user dict.

    No role hydration, no session caches — authorization is decided at gate
    time by ``app.auth.access`` which reads ``user_group_members`` directly.

    Plain ``def`` (not ``async def``) so FastAPI auto-offloads it to the anyio
    thread pool — the body is a synchronous RBAC/token read (``pat_resolver``,
    ``users_repo``, ``is_user_admin``) that on a Postgres instance blocks on a
    sync SQLAlchemy query. Auth runs on nearly every request; under ``async
    def`` a single slow auth query holds the single uvicorn event loop and
    freezes the whole process (→ 503 "system unavailable"). See PR #188's Tier
    1 event-loop unblocking rollout for the convention.
    """
    if is_local_dev_mode():
        user = _get_local_dev_user(conn)
        if user:
            # The same principal swap the cookie path performs below, for the
            # same reason. Dev mode authenticates from configuration rather
            # than from a session cookie, so this branch returns before the
            # one down there — and without the swap here the mode engages by
            # HALVES: the banner renders and the read-only guard refuses
            # writes (both read the ticket directly), while every
            # authorization read still answers for the admin. A page that
            # says "Viewing as X — read-only" while `is_admin` is still true
            # is worse than the mode not working, because it looks like it
            # does. Gated identically to the cookie path: `_maybe_view_as`
            # returns None unless the ticket is in force for this exact
            # caller, so nothing changes when no ticket is active.
            user = _maybe_view_as(user, conn) or user
            user.setdefault("credential_surface", "all")
            _attach_admin_flag(user, conn)
            from app.auth.pat_resolver import _stash_payload

            _stash_payload(request, {"typ": "session"})
            _stash_dev_bearer_session(request, authorization)
            return _stash_user(request, user)
        # Fall through to normal auth if seed missing — surfaces the bug
        # instead of hiding it.

    token = None
    # Whether the credential came from the browser session cookie. Read-only
    # view-as engages for THAT credential only — see _maybe_view_as.
    token_from_cookie = False

    # Try Authorization header first
    if authorization:
        token = bearer_token(authorization)

    # Fallback to cookie (for web UI after OAuth redirect)
    if not token and request:
        token = request.cookies.get("access_token")
        token_from_cookie = bool(token)

    if not token:
        # X-StorageApi-Token is consulted ONLY when no bearer credential and
        # no session cookie are present — a Storage token never shadows an
        # established Agnes credential (spec precedence rule).
        sapi_token = request.headers.get("X-StorageApi-Token") if request is not None else None
        if sapi_token:
            from app.auth.keboola_header import enabled as keboola_header_enabled
            from app.auth.keboola_header import resolve_header_user

            if keboola_header_enabled():
                user, kb_reason = resolve_header_user(sapi_token, request)
                if user:
                    # This credential bypasses resolve_token_to_user, the
                    # seam that keeps Google groups fresh — schedule here too
                    # (a no-op unless the account's groups come from Google).
                    from app.auth.pat_resolver import _schedule_group_resync

                    _schedule_group_resync(user)
                    _attach_admin_flag(user, conn)
                    return _stash_user(request, user)
                if kb_reason == "rate_limited":
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Too many token verification attempts — retry later",
                    )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=_KEBOOLA_HEADER_DETAIL.get(kb_reason, "Invalid or expired token"),
                )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=MISSING_AUTH_HEADER_DETAIL,
        )

    # Shared-secret path for the in-cluster scheduler. Checked before
    # pat_resolver because the scheduler token is not a JWT — feeding it to
    # verify_token() would log a spurious decode warning every cron tick.
    # See app/auth/scheduler_token.py for the threat model.
    from app.auth.scheduler_token import get_scheduler_user, is_scheduler_token

    if is_scheduler_token(token):
        scheduler_user = get_scheduler_user(conn)
        if scheduler_user:
            _attach_admin_flag(scheduler_user, conn)
            return _stash_user(request, scheduler_user)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Scheduler user not provisioned",
        )

    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import PRINCIPAL_TYPES

    user, reason = resolve_token_to_user(conn, token, request)
    if isinstance(user, PRINCIPAL_TYPES):
        # A restricted principal is returned verbatim: it is a frozen
        # dataclass, so ``_attach_admin_flag`` / ``_stash_user`` (both of
        # which assign into the user dict) would raise. It also must never
        # carry ``is_admin`` — the admin seam denies principals outright.
        #
        # The chat-session claim IS stashed first: the per-session BQ scan
        # accumulator (app/api/query.py::_maybe_charge_chat_session_bq_budget)
        # reads request.state.chat_session_id, and without this a scoped
        # agent's (or co-session's) brokered queries would escape the
        # per-session scan cap that scope="chat" promises to keep.
        _stash_chat_session_id_from_token(request, token)
        return user
    if user:
        if token_from_cookie:
            # Read-only view-as: swap the principal for the target's own user
            # row BEFORE the admin flag is computed, so every downstream
            # authorization read keys off the target and nothing keeps the
            # viewer's authority. Returns None (no swap) unless the mode is
            # genuinely in force for this exact caller.
            user = _maybe_view_as(user, conn) or user
        _attach_admin_flag(user, conn)
        # Propagate token kind so audit helpers can tag client_kind correctly
        # AND so `app.auth_context.classify_credential` can tell a durable
        # agent-scoped PAT apart from a plain user PAT — that classifier
        # already reads `token_type == "agent_pat"` (added for the
        # desktop-web IA parity design), but nothing stamped it here until
        # now: an agent PAT resolved through this generic dict branch (as
        # opposed to a live `agent_session` token, which returns an
        # `AgentPrincipal` further up) silently read back as a `session`
        # credential — the widest authority any credential holds, exactly
        # what an agent-scoped PAT must never be mistaken for.
        payload = verify_token(token) or {}
        if payload.get("typ") in ("pat", "agent_pat"):
            user["token_type"] = payload.get("typ")
        from app.auth.pat_resolver import DATA_APP_SERVICE_SCOPE_PREFIX

        scope = payload.get("scope") or ""
        if scope.startswith(DATA_APP_SERVICE_SCOPE_PREFIX):
            user["data_app_slug"] = scope[len(DATA_APP_SERVICE_SCOPE_PREFIX) :]
        # Park chat-session claim on request.state so the BQ scan accumulator
        # in app/api/query.py can charge the per-session budget bucket.
        _stash_chat_session_id_from_token(request, token)
        return _stash_user(request, user)
    raise CredentialRefusal(reason if reason in _AUTH_DETAIL_BY_REASON else "invalid_token")


def _maybe_view_as(user: dict, conn: duckdb.DuckDBPyConnection) -> dict | None:
    """The TARGET's user row when this request is a live read-only view-as,
    else ``None`` (the caller keeps their own identity).

    Each condition below is re-evaluated on EVERY request — the ticket carries no
    authority of its own (``app/auth/view_as.py``), exactly like an
    ``AgentPrincipal``'s intersection is rebuilt per request rather than baked
    into its token:

    1. a ticket is in force (stamped by ``ViewAsReadOnlyMiddleware``, which has
       already verified its signature, its age, and that it was minted for
       whoever this request's session cookie names);
    2. the caller IS that viewer — belt and braces over (1), because this is
       the layer that actually swaps an identity;
    3. the viewer is STILL an admin — demote them and the mode stops applying
       on the next request, with no stale-replay window;
    4. the target still exists and is active.

    Any miss returns ``None``, which is a fail-closed answer in both
    directions: the caller stays themselves (never impersonating) and the
    read-only guard stays engaged until they exit (never silently regaining
    write access under a banner that still says otherwise).

    The returned dict is the target's LIVE row, never anything from the
    ticket — so group membership, deactivation, and grants are all read fresh.
    """
    from app.auth.view_as import active_ticket

    ticket = active_ticket()
    if ticket is None:
        return None
    if str(user.get("id") or "") != ticket.viewer_user_id:
        return None

    from app.auth.access import is_user_admin

    if not is_user_admin(ticket.viewer_user_id, conn):
        return None

    from app.auth.view_as import viewer_still_permitted

    if not viewer_still_permitted(ticket.viewer_user_id, ticket.target_user_id, conn):
        return None

    from src.repositories import users_repo

    target = users_repo().get_by_id(ticket.target_user_id)
    if not target or not bool(target.get("active", True)):
        return None
    from app.auth.scoring_identity import is_scoring_runner

    if is_scoring_runner(target.get("email")):
        return None
    from src.source_access.principal import with_read_actor

    return with_read_actor(target, actor_user_id=ticket.viewer_user_id, via="view_as_ticket")


def _attach_admin_flag(user: dict, conn: duckdb.DuckDBPyConnection) -> None:
    """Inject ``user["is_admin"]`` so templates and route handlers can gate
    admin-only UI without touching the legacy ``users.role`` column.

    v13 nulled out ``users.role`` and moved admin authority onto
    ``user_group_members`` (Admin system group). The web header used to
    gate its admin nav on ``session.user.role == 'admin'``, which silently
    became false for every user — so no admin saw any admin menu items
    after the v13 migration. Computing the flag once per request here
    keeps every consumer in sync with ``app.auth.access.is_user_admin``
    (the same call all server-side admin gates use).

    ``is_admin`` is EFFECTIVE authority, so it honors the elevation consent
    gate: an admin who paused their own elevation gets ``False`` here, because
    ``require_admin`` refuses that request (403 ``admin_elevation_paused``)
    and chrome gated on the raw membership sent them straight into it — the
    rail kept an Admin row that only ever produced an error page. The
    middleware stamps the pause before authentication (see app/main.py), so
    the flag is resolvable at this point.

    ``is_admin_paused`` carries the difference — in the Admin group, but
    paused — so chrome can say *why* the admin surfaces are gone and link to
    the switch (on /settings/profile, deliberately outside admin-gated UI, so a
    paused admin is never stranded). Enforcement paths keep calling
    ``is_user_admin`` / ``require_admin`` directly; this pair is for
    rendering.
    """
    from app.auth.access import is_user_admin
    from app.auth.elevation import elevation_paused

    user_id = user.get("id")
    if user_id:
        try:
            in_admin_group = is_user_admin(user_id, conn)
        except Exception:
            in_admin_group = False
        # Subject-scoped: the pause is this person pausing their own god-mode
        # (an unstamped caller still honors it — reduction is always safe).
        paused = bool(in_admin_group) and elevation_paused(str(user_id))
        user["is_admin"] = bool(in_admin_group) and not paused
        user["is_admin_paused"] = paused
    else:
        user["is_admin"] = False
        user["is_admin_paused"] = False


def get_optional_user(
    request: Request = None,
    authorization: str | None = Header(None),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict | None:
    """Like get_current_user but returns None instead of 401 if no token.

    Plain ``def`` (not ``async def``) so FastAPI offloads it to the anyio
    thread pool — same Tier 1 rationale as ``get_current_user``, which it
    calls synchronously (a direct call, not via ``Depends``).
    """
    try:
        return get_current_user(request=request, authorization=authorization, conn=conn)
    except HTTPException:
        return None


_CHAT_SESSION_TOKEN_TYPES = frozenset({"agent_session"})


def _request_credential(request: Request) -> tuple[str | None, dict]:
    token = bearer_token(request.headers.get("authorization", ""))
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        return None, {}
    return token, verify_token_allow_expired(token) or {}


def request_credential_anchor_claims(request: Request) -> dict[str, Any]:
    from app.auth.pat_resolver import credential_anchor_claims

    authenticated_payload = getattr(request.state, "token_payload", None) or {}
    return credential_anchor_claims(authenticated_payload, request_credential_token(request))


def request_credential_lineage_claims(request: Request) -> dict[str, Any]:
    from app.auth.pat_resolver import lineage_claims

    return lineage_claims(getattr(request.state, "token_payload", None) or {})


def request_credential_token(request: Request) -> str | None:
    token, _payload = _request_credential(request)
    return token


def non_interactive_credential_kind(request: Request) -> str | None:
    """Name the non-interactive credential kind on ``request``, or None.

    Returns a short noun phrase — ``"a Storage API token"``, ``"a service
    token"``, ``"a PAT"``, ``"a chat-session credential"``, ``"an MCP
    connector token"`` — naming why this request must not be treated as an
    interactive session, or ``None`` when it carries one (a browser cookie /
    session JWT) or no credential at all.

    A chat-session credential is any JWT minted for a chat sandbox: the
    broker's replay identity (``scope="chat"``, or ``typ`` ``agent_session``) and the per-user runner token. It is a session JWT by
    shape, but the sandbox's agent drives it, not a person.

    This is the single definition of the rule ``require_session_token``
    enforces. It is a plain function, not a dependency, so surfaces that
    CANNOT take a FastAPI ``Depends(...)`` — the plain-Starlette OAuth
    consent bridge in ``app.auth.mcp_oauth``, which is deliberately kept off
    the documented JSON-API surface — apply the identical classification
    instead of growing a second, silently drifting hand-rolled copy. A
    hand-rolled copy is exactly how the MCP-OAuth consent route came to
    accept a plain PAT for minting a 30-day refresh token.

    Note this classifies the CREDENTIAL, not the caller's authority: it says
    nothing about whether the token is valid, live, or authorized. Callers
    must still authenticate the request separately.
    """
    token, payload = _request_credential(request)
    if not token and request.headers.get("x-storageapi-token"):
        # A request authenticated by the X-StorageApi-Token header is a
        # non-interactive service credential (get_current_user resolved it) —
        # it must never mint PATs, connect MCP, or manage agents, exactly
        # like a PAT. Without this check the header path would be classified
        # as an interactive session because only Authorization/cookie are
        # inspected here.
        return "a Storage API token"
    return _non_interactive_token_kind(token, payload)


def non_interactive_token_kind(token: str) -> str | None:
    return _non_interactive_token_kind(token, verify_token_allow_expired(token) or {})


def _non_interactive_token_kind(token: str | None, payload: dict) -> str | None:
    if token:
        from app.auth.scheduler_token import is_scheduler_token

        if is_scheduler_token(token):
            return "a service token"
        from app.auth.pat_resolver import _PAT_LIKE_TYPES

        if payload.get("typ") in _PAT_LIKE_TYPES:
            return "a PAT"
        if payload.get("typ") in _CHAT_SESSION_TOKEN_TYPES or payload.get("scope") == "chat":
            return "a chat-session credential"
        if payload.get("scope") == "mcp-oauth":
            return "an MCP connector token"
    return None


_SESSION_CREDENTIAL_MISMATCH_HINT = (
    "This credential was issued for another conversation and can only act in that one. "
    "Start a new conversation, or delegate to an agent, instead of driving this one."
)


def refuse_driving_another_session(request: Request, user: Any, session_id: str) -> None:
    from app.auth.session_binding import drives_another_session

    if drives_another_session(request, user, session_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "session_credential_mismatch", "hint": _SESSION_CREDENTIAL_MISMATCH_HINT},
        )


def revocable_credential_id(request: Request) -> str | None:
    """Id of the revocable credential authenticating ``request``, or None.

    Returns the ``jti`` of a PAT-like token (``typ`` in
    ``pat_resolver._PAT_LIKE_TYPES``) — the only credential kinds backed by a
    ``personal_access_tokens`` row that an operator can actually revoke. Every
    other kind (browser cookie / session JWT, the chat-runner token, the
    scheduler shared secret, local-dev bypass, no credential at all) returns
    None: there is no row to bind to, so a token minted from one is
    unconstrained exactly as it was before.

    Classifies the CREDENTIAL, not the caller's authority: it says nothing
    about whether the token is valid, live, or authorized. Callers must still
    authenticate the request separately — in practice this runs behind
    ``get_current_user``, which has already done so.
    """
    _token, payload = _request_credential(request)
    from app.auth.pat_resolver import _PAT_LIKE_TYPES

    if payload.get("typ") not in _PAT_LIKE_TYPES:
        return None
    return payload.get("jti") or None


def is_chat_session_credential(request: Request) -> bool:
    _token, payload = _request_credential(request)
    return bool(payload.get("typ") in _CHAT_SESSION_TOKEN_TYPES or payload.get("scope") == "chat")


def credential_chat_session_id(request: Request) -> str | None:
    stashed = getattr(request.state, "chat_session_id", None)
    if stashed:
        return str(stashed)
    _token, payload = _request_credential(request)
    session_id = payload.get("chat_session_id")
    return str(session_id) if session_id else None


def credential_type(request: Request) -> str | None:
    _token, payload = _request_credential(request)
    typ = payload.get("typ")
    return str(typ) if typ else None


def is_mcp_connector_credential(request: Request) -> bool:
    _token, payload = _request_credential(request)
    return bool(
        payload.get("typ") == "session" and payload.get("scope") == "mcp-oauth" and "chat_session_id" not in payload
    )


def is_agent_surface_credential(request: Request) -> bool:
    _token, payload = _request_credential(request)
    return bool(payload.get("typ") in _CHAT_SESSION_TOKEN_TYPES or payload.get("scope") in ("chat", "mcp-oauth"))


def is_chat_admin_principal_credential(request: Request) -> bool:
    from app.auth.admin_gate import ADMIN_CHANGE_CLAIM

    _token, payload = _request_credential(request)
    return bool(
        payload.get("scope") == "chat" and (payload.get("admin_gate_closed") is True or ADMIN_CHANGE_CLAIM in payload)
    )


def _route_accepts_admin_change(request: Request) -> bool:
    app = request.scope.get("app")
    if app is None:
        return False
    from app.auth.admin_routes import classify

    return classify(app, request.method, request.url.path).kind in ("admin", "admin_on_refusal")


def refuse_agent_surface_credential(request: Request) -> None:
    from app.auth.admin_gate import verified_admin_change

    _token, payload = _request_credential(request)
    if verified_admin_change(request, payload, bound=True) is not None and _route_accepts_admin_change(request):
        return
    if is_agent_surface_credential(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_credential_refusal("sandbox_credential_not_allowed", _SANDBOX_CREDENTIAL_MESSAGE),
        )


def require_session_token(request: Request, user: dict = Depends(get_current_user)) -> dict:
    """Like get_current_user but rejects every non-interactive token kind —
    for endpoints that must not be callable via a long-lived service or CI
    credential (e.g. creating new tokens, changing password).

    Two non-interactive paths exist today:

    1. **PAT / agent PAT** — JWT with ``typ`` in ``pat_resolver._PAT_LIKE_TYPES``
       (``"pat"`` or ``"agent_pat"``). Detected by decoding the JWT and
       inspecting the claim. Agent PATs are already surface-allowlisted to
       ``/api/v1/{agents,sessions,jobs}/`` in ``pat_resolver``, but that
       allowlist is enforced in ``resolve_token_to_user`` — this dependency
       runs independently (via ``get_current_user``), so it must reject them
       here too, the same as a plain PAT.
    2. **Scheduler shared secret** — opaque string equal to
       ``SCHEDULER_API_TOKEN``. Not a JWT, so ``verify_token`` returns None
       and the PAT-claim check would silently pass — meaning a caller
       holding the scheduler secret could mint persistent PATs through
       ``POST /auth/tokens`` that survive a secret rotation. Explicit
       check here closes that bypass.

    The classification itself lives in ``non_interactive_credential_kind``
    so non-FastAPI surfaces can reuse it verbatim.

    Plain ``def`` (not ``async def``) so FastAPI offloads it to the anyio
    thread pool — the body is sync token inspection + the sync RBAC read in
    the ``get_current_user`` dependency it depends on (Tier 1, PR #188).
    """
    kind = non_interactive_credential_kind(request)
    if kind is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_interactive_session_required(f"This endpoint requires an interactive session, not {kind}."),
        )
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_interactive_session_required("This endpoint requires an interactive session."),
        )
    return user


def _credential_refusal(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _interactive_session_required(prefix: str) -> dict:
    return _credential_refusal(
        "interactive_session_required",
        f"{prefix} A different token will not help; do this in the web UI.",
    )


_STACK_SURFACE_MESSAGE = (
    "This action needs an interactive session or your own full-surface personal token. "
    "The token `agnes auth login` stores is stack-surface. Create a full-surface token on your profile's "
    "tokens page in the web UI and load it with `agnes auth import-token`. That makes this CLI credential "
    "able to control spending: never put it in a sandbox or chat. An admin can instead run `agnes auth elevate` "
    "for one hour of full access."
)


_SANDBOX_CREDENTIAL_MESSAGE = (
    "This action cannot be done from a chat or agent sandbox or a connector token. "
    "Ask the person to do it in the web UI."
)


def _surface_refusal(surface: str, payload: dict) -> dict:
    if payload.get("typ") == "pat" and surface == "stack":
        return _credential_refusal("stack_surface_credential", _STACK_SURFACE_MESSAGE)
    if payload.get("typ") == "pat":
        return _credential_refusal(
            "credential_surface_not_allowed",
            "This token's surface is not allowed here. Use an interactive session or your own full-surface personal token.",
        )
    return _credential_refusal("sandbox_credential_not_allowed", _SANDBOX_CREDENTIAL_MESSAGE)


_OWN_SIGN_IN_PAT_SCOPES = frozenset({"cli-login", "general"})


def require_session_or_user_pat(*, allow_stack_surface: bool = False, stack_surface_login_token_only: bool = False):
    """Factory for a dependency like ``require_session_token``, but ALSO
    accepting a user PAT (``typ="pat"``).

    Motivation: ``agnes agent list`` — the very command `agnes chat`'s own
    error text points a caller at — must work for a normally-logged-in
    analyst's own PAT, not force a fresh interactive session just to
    discover which agents exist. ``agnes login`` / ``agnes init`` both mint
    ``surface='stack'`` PATs by default (`app/api/cli_auth.py`), so a fix
    that only accepted ``surface='all'`` would not actually help the common
    case — see (3) below.

    ``allow_stack_surface`` (default ``False``) controls whether a
    ``surface='stack'`` PAT qualifies, on top of a full-surface
    (``surface='all'``) one, which always qualifies:

    - ``allow_stack_surface=True`` — used by ``GET /api/v1/agents``,
      ``GET /api/v1/agents/{id}``, ``GET /api/v1/agents/{slug}/schedules``.
      ``surface='stack'`` narrows *data reads* (it drops an admin's
      god-mode short-circuit to the analyst stack branch — see
      ``src/rbac.py``'s ``_credential_surface``); it was never meant to hide
      the caller's own agent *metadata* (name, slug, scope shape, schedule
      cadence), and accepting it here never widens data access.
    - ``allow_stack_surface=False`` (default) — used by
      ``GET /api/v1/agents/{id}/memories``. A memory notebook can hold
      free-text content the owner wrote or an agent inferred, the most
      sensitive of the four read surfaces — kept on the conservative
      full-surface-PAT-or-session default; reviewers may widen this later.

    Still rejects, fail-closed, regardless of ``allow_stack_surface``:

    1. **Every restricted principal** (``AgentPrincipal``,
       ``PRINCIPAL_TYPES``) — neither carries a single owner identity these
       owner-scoped reads can run against, and an ``AgentPrincipal`` is the
       sandbox's own narrowed credential, which must never drive the
       owner-facing agent API.
    2. **An agent-scoped PAT** (``typ="agent_pat"``) — an agent must never
       enumerate or read its OWNER's *other* agents just because it holds a
       PAT. Denied unconditionally, regardless of surface.
    3. **Scheduler shared secret / ``X-StorageApi-Token`` header credential**
       — same non-interactive-service exclusions as ``require_session_token``.
    4. **Any ``credential_surface`` value other than ``'all'`` or (when
       allowed) ``'stack'``** — an unrecognized/future surface value fails
       closed rather than silently qualifying.

    The surface check in (4) applies to EVERY credential that carries a
    ``credential_surface`` tag, not just ``typ="pat"`` ones. Two non-PAT
    credential kinds are also stamped ``credential_surface="stack"`` by
    ``resolve_token_to_user`` (``app/auth/pat_resolver.py``): a session JWT
    minted for an AGENT surface — the chat-sandbox token from
    ``mint_session_jwt`` (no ``typ`` claim at all) and an MCP-OAuth connector
    token (``typ="session"``, ``scope="mcp-oauth"``). Gating the surface
    check on ``typ in _PAT_LIKE_TYPES`` would let both slip through
    unchecked on every route including ``memories`` — the same rule must
    apply to them as to a PAT carrying the same surface tag. A credential
    with no ``credential_surface`` key at all (a genuine interactive browser
    session) reads as ``'all'``, same convention as
    ``src/rbac.py``'s ``_credential_surface`` helper, and is unaffected.
    """

    def _dependency(request: Request, user: dict = Depends(get_current_user)) -> dict:
        """Plain ``def`` — same Tier 1 threadpool convention as
        ``require_session_token`` (PR #188)."""
        from app.auth.session_principal import PRINCIPAL_TYPES

        if isinstance(user, PRINCIPAL_TYPES):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_credential_refusal(
                    "restricted_principal_not_allowed",
                    "This action is reserved for the person who owns the agent. Ask them to do it in the web UI.",
                ),
            )

        token = bearer_token(request.headers.get("authorization", ""))
        if not token and request:
            token = request.cookies.get("access_token")
        if not token and request.headers.get("x-storageapi-token"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_credential_refusal(
                    "storage_token_not_allowed",
                    "This endpoint requires an interactive session or a personal access token, not a Storage API token.",
                ),
            )
        if token:
            from app.auth.scheduler_token import is_scheduler_token

            if is_scheduler_token(token):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_credential_refusal(
                        "service_token_not_allowed",
                        "This endpoint requires an interactive session or a personal access token, not a service token.",
                    ),
                )
            from app.auth.jwt import verify_token

            payload = verify_token(token) or {}
            if payload.get("typ") == "agent_pat":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_credential_refusal(
                        "agent_pat_not_allowed",
                        "Agent tokens cannot do this. Ask the person who owns the agent to do it in the web UI.",
                    ),
                )

            # Surface check is keyed on the RESOLVED credential_surface, not
            # on typ — a sandbox (mint_session_jwt) or MCP-OAuth token
            # carrying credential_surface='stack' must be held to the same
            # rule as a surface='stack' PAT (see docstring). No key at all
            # reads as 'all' and always qualifies.
            surface = user.get("credential_surface")
            if surface is not None and surface != "all":
                qualifies = allow_stack_surface and surface == "stack"
                if qualifies and stack_surface_login_token_only:
                    qualifies = payload.get("typ") == "pat" and payload.get("scope") in _OWN_SIGN_IN_PAT_SCOPES
                if not qualifies:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=_surface_refusal(surface, payload),
                    )
        return user

    return _dependency


_human_credential_base = require_session_or_user_pat(allow_stack_surface=False)
_own_person_credential_base = require_session_or_user_pat(allow_stack_surface=True)


def require_human_credential(request: Request, user: dict = Depends(get_current_user)) -> dict:
    return _refuse_sandbox(request, _human_credential_base(request, user))


def require_own_person_credential(request: Request, user: dict = Depends(get_current_user)) -> dict:
    user = _refuse_sandbox(request, _own_person_credential_base(request, user))
    if is_mcp_connector_credential(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_credential_refusal(
                "connector_credential_not_allowed",
                "This action is reserved for a person in the web UI or with the token `agnes auth login` stores. "
                "A connector token cannot do it.",
            ),
        )
    return user


def _refuse_sandbox(request: Request, user: dict) -> dict:
    denied = HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=_credential_refusal(
            "sandbox_credential_not_allowed",
            "This action is reserved for a person acting in the web UI or with their own token. "
            "It cannot be done from a chat or agent sandbox; ask the person to do it in the web UI.",
        ),
    )
    state = getattr(request, "state", None)
    if getattr(state, "chat_session_id", None):
        raise denied
    payload = getattr(state, "token_payload", None) or {}
    if payload.get("scope") == "chat" or payload.get("chat_session_id"):
        raise denied
    return user


_PERSON_PAT_SCOPES = frozenset({"cli-login", "general", "bootstrap-analyst"})


def is_person_token_payload(payload: dict | None) -> bool:
    if not payload:
        return False
    scope = payload.get("scope")
    if payload.get("typ") == "session":
        return scope is None
    if payload.get("typ") == "pat":
        return scope is None or scope in _PERSON_PAT_SCOPES
    return False


def require_person_credential(request: Request, user: dict = Depends(get_current_user)) -> dict:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    payload = getattr(request.state, "token_payload", None)
    if isinstance(user, PRINCIPAL_TYPES) or not is_person(user) or not is_person_token_payload(payload):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This endpoint requires a signed-in person's session or their own personal access token",
        )
    return user


def require_person_or_their_agent_surface(request: Request, user: dict = Depends(get_current_user)) -> dict:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    payload = getattr(request.state, "token_payload", None) or {}
    agent_surface = payload.get("typ") in _CHAT_SESSION_TOKEN_TYPES or payload.get("scope") in ("chat", "mcp-oauth")
    acting_directly = is_person_token_payload(payload) or agent_surface
    if isinstance(user, PRINCIPAL_TYPES) or not is_person(user) or not acting_directly:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_credential_refusal(
                "person_credential_required",
                "This action is reserved for a person: in the web UI, with their own token, or in their own chat. "
                "An agent that runs with its own narrowed scope cannot do it.",
            ),
        )
    return user


def reject_keboola_header_credential(user: dict = Depends(get_current_user)) -> dict:
    """Block the X-StorageApi-Token header credential from routes that mint
    durable follow-on credentials — a Cowork setup bundle (setup token +
    pre-baked PAT), or a data-app service/git-push/preview-cookie token.

    Narrower than ``require_session_token``: it rejects ONLY
    ``token_type == "keboola_token"`` (the header path), not a regular PAT.
    Blocking PATs here too would be a second, unrelated hardening (tracked
    separately — #1292) and is out of scope for closing this laundering
    hole: a Storage API token — a data-plane credential meant for
    programmatic Storage access, never displayed to the holder as an
    Agnes login — must never be exchanged for a persistent Agnes PAT or a
    data-app credential, exactly as ``require_session_token`` already
    guarantees for the endpoints it gates (token issuance, MCP connect,
    agent management).

    Applied as a route-level dependency (``dependencies=[Depends(...)]`` on
    the ``@router`` decorator) rather than a handler parameter, so the
    handler's own ``user: dict = Depends(get_current_user)`` keeps
    populating ``user`` — FastAPI's per-request dependency cache dedupes
    the two ``Depends(get_current_user)`` calls, so auth only runs once.

    Plain ``def`` — same Tier 1 threadpool convention as
    ``require_session_token`` (PR #188): the body is a synchronous dict
    read, and ``async def`` would offload nothing while risking blocking
    the event loop if ``get_current_user`` itself ever grows a blocking
    call.
    """
    if isinstance(user, dict) and user.get("token_type") == "keboola_token":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This endpoint requires an interactive or PAT session, not a Storage API token",
        )
    return user
