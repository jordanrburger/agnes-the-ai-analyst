"""Outbound MCP OAuth connect flow — authorize + callback + disconnect
(2026-07-30 outbound MCP OAuth sources spec §3, PR 2).

Route prefix note: the callback lives under ``/api/mcp/oauth-client/`` —
deliberately distinct from the INBOUND issuer's ``/api/mcp/oauth/*``
(consent, token — Agnes acting as the authorization server, see
``app/auth/mcp_oauth.py``) so the OpenAPI surface keeps the two OAuth roles
visually separate.

Security posture (spec §6, all enforced below):

* **state** — signed (``app.auth.oauth_connect_state``), 10-minute max age,
  single-use (the backing ``mcp_oauth_flows`` row is deleted by
  ``consume()`` on first read), bound to the session user at callback
  (login-CSRF: the callback's authenticated session must match the state's
  ``user_id``, and the flow's stored ``user_id``/``source_id`` must both
  agree — three-way check).
* **PKCE** — the verifier is generated and stored server-side
  (``mcp_oauth_flows``, Fernet-encrypted) at authorize time; never exposed
  to the browser.
* **Mix-up defense (RFC 9700 §4.4)** — the token endpoint and client
  identity used at redemption come ONLY from
  ``mcp_source_oauth_clients[state.source_id]``, resolved server-side from
  the DB, never from callback query params or an AS response.
* **Grant gating** — ``_require_source_grant`` (shared with the my-secret
  endpoints) runs at authorize AND is re-checked at callback, since grants
  may have been revoked while the user was away at the AS. Both mutating
  endpoints are ``deny_principal`` — connect/disconnect are human-only.
* **RFC 9207** — schema v109 does not persist whether the AS advertises
  ``authorization_response_iss_parameter_supported`` (see the design doc's
  §1 table), so there is no stored flag to key an ``iss`` check off; this
  defense-in-depth layer is deferred to spec §7 PR 3 rather than guessing.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.auth.dependencies import get_current_user, get_optional_user
from app.auth.oauth_connect_state import ConnectStateInvalid, sign_connect_state, verify_connect_state
from app.chat.session_principal_guard import deny_principal
from app.secrets_vault import VaultKeyNotConfiguredError
from connectors.mcp.client import exc_summary as _exc_summary
from connectors.mcp.google_oauth import authorize_params_for, client_secret_for
from src.net.ssrf_safe_client import SSRFRejected
from src.repositories import (
    audit_repo,
    mcp_oauth_flows_repo,
    mcp_source_oauth_clients_repo,
    mcp_sources_repo,
    mcp_user_oauth_tokens_repo,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mcp", tags=["mcp-oauth-connect"])

#: Same cap family as ``mcp_user_secrets._TEST_CONNECTION_RATE_LIMIT_PM`` —
#: authorize doesn't itself make an outbound call, but it does mint a
#: DB-backed flow row per hit, and a client_id/redirect_uri leak from the
#: 302 target is worth throttling anyway.
_AUTHORIZE_RATE_LIMIT_PM = 6

#: Fixed error-code → user-facing message map for the /me/connections banner.
#: The callback redirect carries ONLY a code from this dict; the web page maps
#: it back to the fixed message and renders :data:`CONNECT_ERROR_FALLBACK` for
#: anything else, so no free text — ours or a crafted link's — ever reaches the
#: Agnes-branded banner (Devin Review on #1130).
CONNECT_ERROR_MESSAGES: dict[str, str] = {
    "as_denied": "you declined the authorization request",
    "as_rejected": "the authorization server rejected the request",
    "as_unauthorized_client": "this client is not authorized at the authorization server",
    "as_invalid_scope": "the authorization server rejected the requested scope",
    "as_server_error": "the authorization server reported an internal error",
    "as_unavailable": "the authorization server is temporarily unavailable — try again",
    "as_error": "the authorization server returned an error — try again",
    "missing_code_or_state": "the authorization server's redirect was incomplete — try again",
    "state_invalid": "the connect request is invalid or expired — try again",
    "flow_used_or_expired": "the connect request was already used or expired — try again",
    "session_mismatch": "the connect request does not match your session — try again",
    "source_missing": "the source no longer exists",
    "source_not_oauth": "the source is no longer configured for OAuth connect",
    "not_granted": "you no longer have access to this source",
    "client_registration_missing": "the OAuth client registration is missing — contact your admin",
    "public_url_unset": "the server's public URL is not configured — contact your admin",
    "token_exchange_failed": "token exchange with the authorization server failed — try again or contact your admin",
    "as_unreachable": "could not reach the authorization server — try again or contact your admin",
    "as_address_rejected": "the authorization server's address was rejected — contact your admin",
    "vault_key_not_configured": "the server's vault key is not configured — contact your admin",
    "rate_limited": "too many connect attempts — wait a minute and try again",
}

#: Rendered for any ``?connect_error=`` value not in the map — including
#: hand-crafted links.
CONNECT_ERROR_FALLBACK = "the connection attempt failed — try again or contact your admin"


_ADMIN_CONNECT_ERROR_MESSAGES: dict[str, str] = {
    "client_registration_missing": "no OAuth client is registered for this source yet — register one below, then reconnect",
    "public_url_unset": "no public URL is configured for this server — set one at /admin/server-config, then reconnect",
}


def admin_connect_error_message(code: str) -> str:
    if not code:
        return ""
    return _ADMIN_CONNECT_ERROR_MESSAGES.get(code) or CONNECT_ERROR_MESSAGES.get(code, CONNECT_ERROR_FALLBACK)


def _audit(actor_id: str, action: str, resource: str, params: dict[str, Any] | None = None) -> None:
    """Best-effort audit row. Mirrors ``app/api/admin_mcp._audit`` — never
    raises, and never carries token/code material (callers pass only
    booleans/ids)."""
    try:
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params=params or {})
    except Exception:
        logger.warning("audit log failed for %s/%s", action, resource)


def _get_source_or_404(source_id: str) -> dict[str, Any]:
    src = mcp_sources_repo().get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    return src


def _err_redirect(
    code: str,
    retry_source_id: str | None = None,
    *,
    origin: str = "connections",
    source_id: str | None = None,
    session_id: str = "",
) -> RedirectResponse:
    if code not in CONNECT_ERROR_MESSAGES:
        code = "connect_failed"  # renders CONNECT_ERROR_FALLBACK on the page
    if origin == "chat" and session_id:
        url = f"{_chat_path(session_id)}&connect_error={quote(code)}"
        if source_id:
            url += f"&connect_source={quote(source_id, safe='')}"
        return RedirectResponse(url=url, status_code=303)
    if origin == "admin" and source_id:
        return RedirectResponse(
            url=f"/admin/mcp-sources/{quote(source_id)}?connect_error={quote(code)}", status_code=303
        )
    if origin == "library" and source_id:
        return RedirectResponse(
            url=f"{_library_panel_path(source_id)}&connect_error={quote(code)}&retry={quote(source_id, safe='')}",
            status_code=303,
        )
    url = f"/settings/connections?connect_error={quote(code)}"
    if retry_source_id:
        url += f"&retry={quote(retry_source_id)}"
    return RedirectResponse(url=url, status_code=303)


@router.get("/sources/{source_id}/oauth/authorize")
async def authorize_oauth_connect(
    source_id: str,
    origin: str = "connections",
    session: str = "",
    user: dict | None = Depends(get_optional_user),
):
    """Kick off the browser authorization-code + PKCE flow for ``source_id``."""
    from app.api.admin_mcp import _oauth_redirect_uri, _require_oauth_source
    from app.api.mcp_policy import RateLimited, check_rate_limit
    from app.api.mcp_user_secrets import _require_source_grant
    from app.auth.access import is_admin_session
    from app.auth.oauth_connect_state import _VALID_ORIGINS
    from connectors.mcp.oauth_client import generate_pkce_pair

    if origin not in _VALID_ORIGINS:
        origin = "connections"

    if user is None:
        # A browser without a live Agnes session (fresh profile, or the CLI's
        # printed URL opened elsewhere) bounces through login and returns to
        # this authorize URL to continue the flow (Devin Review on #1130).
        next_url = f"/api/mcp/sources/{source_id}/oauth/authorize"
        if origin != "connections":
            next_url += f"?origin={quote(origin)}"
            if origin == "chat" and session:
                next_url += f"&session={quote(session, safe='')}"
        return RedirectResponse(url=f"/login?next={quote(next_url)}", status_code=303)
    deny_principal(user)
    if origin == "admin" and not is_admin_session(user):
        origin = "connections"
    if origin == "chat" and not _chat_return_allowed(session, user):
        origin, session = "connections", ""
    if origin != "chat":
        session = ""
    # This GET is a browser navigation (the Connect button / the CLI-opened
    src = mcp_sources_repo().get(source_id)
    if src is None:
        return _err_redirect("source_missing", origin=origin, source_id=source_id, session_id=session)
    try:
        _require_oauth_source(src)
    except HTTPException:
        return _err_redirect("source_not_oauth", origin=origin, source_id=source_id, session_id=session)
    # Deliberate deviation from the sync-map's `Depends(require_resource_access)`
    # idiom (verify_syncmap WARNs here): per-source MCP access is governed by
    # tool_registry grants, not the generic ResourceType framework, and this
    # inline gate is the SAME one the sibling `my-secret` endpoints have used
    # since #919 — one mechanism, no drift. Swapping to ResourceType would mean
    # refactoring the whole passthrough authorization subsystem (out of scope).
    try:
        _require_source_grant(source_id, user)
    except HTTPException:
        return _err_redirect("not_granted", origin=origin, source_id=source_id, session_id=session)
    try:
        check_rate_limit(f"oauth-authorize:{source_id}", user["id"], _AUTHORIZE_RATE_LIMIT_PM)
    except RateLimited:
        return _err_redirect(
            "rate_limited", retry_source_id=source_id, origin=origin, source_id=source_id, session_id=session
        )

    client_row = mcp_source_oauth_clients_repo().get(source_id)
    if client_row is None:
        return _err_redirect(
            "client_registration_missing",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=session,
        )

    flows_repo = mcp_oauth_flows_repo()
    flows_repo.sweep_expired()  # opportunistic housekeeping, not load-bearing

    verifier, challenge = generate_pkce_pair()
    nonce = uuid.uuid4().hex
    try:
        flows_repo.create(nonce, source_id, user["id"], verifier)
    except VaultKeyNotConfiguredError:
        return _err_redirect(
            "vault_key_not_configured",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=session,
        )

    try:
        redirect_uri = _oauth_redirect_uri()
    except HTTPException:
        # public_url unset raises HTTPException(409) — same friendly landing
        # as the callback's sibling branch.
        return _err_redirect(
            "public_url_unset", retry_source_id=source_id, origin=origin, source_id=source_id, session_id=session
        )

    state = sign_connect_state(source_id, user["id"], nonce, origin=origin, session_id=session)
    params: dict[str, str] = {
        "client_id": client_row["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    scopes = client_row.get("scopes")
    if scopes:
        params["scope"] = scopes
    params.update(authorize_params_for(client_row["authorization_endpoint"]))
    # The registered endpoint may already carry query parameters — join with
    # '&' in that case, never a second '?' (Devin Review on #1130).
    sep = "&" if urlparse(client_row["authorization_endpoint"]).query else "?"
    url = f"{client_row['authorization_endpoint']}{sep}{urlencode(params)}"
    return RedirectResponse(url=url, status_code=302)


@router.get("/oauth-client/callback")
async def oauth_connect_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    user: dict | None = Depends(get_optional_user),
):
    """Authorization-code redemption: the upstream AS redirects the browser here after authorize or decline."""
    from app.api.admin_mcp import _require_oauth_source
    from app.api.mcp_user_secrets import _require_source_grant
    from connectors.mcp.oauth_client import (
        OAuthTokenError,
        OAuthTransportError,
        build_oauth_http_client,
        exchange_code_for_token,
        mcp_oauth_allowed_private_hosts,
    )

    if user is None:
        # The Agnes session can expire while the user is away at the AS —
        # this is a browser landing page, so bounce through login instead of
        # a bare 401 JSON body (Devin Review on #1130). The connect flow
        # itself is lost (the state outlives the round-trip but the flow
        # nonce may expire) — /me/connections shows the Connect button again.
        return RedirectResponse(url=f"/login?next={quote(_login_return_path(state), safe='/')}", status_code=303)
    deny_principal(user)

    early_origin, early_source_id, early_session = "connections", None, ""
    if state:
        try:
            _peek = verify_connect_state(state)
            early_origin, early_source_id = _return_origin(_peek["origin"], user), _peek["source_id"]
            early_session = _peek["session_id"]
            if early_origin == "chat" and not _chat_return_allowed(early_session, user):
                early_origin, early_session = "connections", ""
        except ConnectStateInvalid:
            pass

    if error:
        # NEVER echo error/error_description — the callback URL is openable
        # by anyone (crafted link), so its params are attacker-controllable
        # text that must not render as an Agnes banner (Devin Review on
        # #1130). Map known RFC 6749 codes to our fixed banner codes instead.
        _AS_CODES = {
            "access_denied": "as_denied",
            "invalid_request": "as_rejected",
            "unauthorized_client": "as_unauthorized_client",
            "unsupported_response_type": "as_rejected",
            "invalid_scope": "as_invalid_scope",
            "server_error": "as_server_error",
            "temporarily_unavailable": "as_unavailable",
        }
        logger.warning("mcp oauth callback error param: %s", (error or "")[:100])
        return _err_redirect(
            _AS_CODES.get(error, "as_error"), origin=early_origin, source_id=early_source_id, session_id=early_session
        )
    if not code or not state:
        return _err_redirect(
            "missing_code_or_state", origin=early_origin, source_id=early_source_id, session_id=early_session
        )

    try:
        state_data = verify_connect_state(state)
    except ConnectStateInvalid as exc:
        logger.info("mcp oauth callback state invalid: %s", exc)
        return _err_redirect("state_invalid", origin=early_origin, source_id=early_source_id, session_id=early_session)

    origin = _return_origin(state_data["origin"], user)
    chat_session = state_data["session_id"]
    if origin == "chat" and not _chat_return_allowed(chat_session, user):
        origin, chat_session = "connections", ""

    # Single-use: a second callback for the same nonce (replay, or a user
    # who double-clicks "authorize") gets None and a generic error.
    flow = mcp_oauth_flows_repo().consume(state_data["nonce"])
    if flow is None:
        return _err_redirect(
            "flow_used_or_expired",
            retry_source_id=state_data["source_id"],
            origin=origin,
            source_id=state_data["source_id"],
            session_id=chat_session,
        )

    # Login-CSRF + mix-up guard: the signed state, the DB-backed flow row,
    # and the CURRENT session must all agree on who/what this flow is for.
    if flow["user_id"] != user.get("id") or flow["source_id"] != state_data["source_id"]:
        logger.warning(
            "mcp oauth callback state/session/flow mismatch (state.source=%s flow.source=%s)",
            state_data.get("source_id"),
            flow.get("source_id"),
        )
        return _err_redirect(
            "session_mismatch", origin=origin, source_id=state_data["source_id"], session_id=chat_session
        )

    source_id = state_data["source_id"]
    src = mcp_sources_repo().get(source_id)
    if src is None:
        return _err_redirect("source_missing", origin=origin, source_id=source_id, session_id=chat_session)
    try:
        _require_oauth_source(src)
    except HTTPException:
        return _err_redirect("source_not_oauth", origin=origin, source_id=source_id, session_id=chat_session)
    try:
        # Re-check the grant: it may have been revoked while the user was
        # away at the AS (spec §3).
        _require_source_grant(source_id, user)
    except HTTPException:
        return _err_redirect("not_granted", origin=origin, source_id=source_id, session_id=chat_session)

    client_row = mcp_source_oauth_clients_repo().get(source_id)
    if client_row is None:
        return _err_redirect(
            "client_registration_missing",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=chat_session,
        )

    from app.api.admin_mcp import _oauth_redirect_uri

    try:
        redirect_uri = _oauth_redirect_uri()
    except HTTPException:
        # public_url unset raises HTTPException(409) — on the browser-facing
        return _err_redirect(
            "public_url_unset", retry_source_id=source_id, origin=origin, source_id=source_id, session_id=chat_session
        )

    try:
        async with build_oauth_http_client(allowed_private_hosts=await asyncio.to_thread(mcp_oauth_allowed_private_hosts)) as http_client:
            token_set = await exchange_code_for_token(
                token_endpoint=client_row["token_endpoint"],
                client_id=client_row["client_id"],
                client_secret=client_secret_for(client_row),
                code=code,
                redirect_uri=redirect_uri,
                code_verifier=flow["pkce_verifier"],
                client=http_client,
            )
    except OAuthTransportError as exc:
        # Unreachable AS (DNS/TCP/TLS/timeout) — the exchange wrapper folds
        # httpx transport failures into this subclass, so catching bare
        # httpx.HTTPError here would be dead code (Devin Review on #1130).
        logger.warning("mcp oauth token exchange transport error for source=%s: %s", source_id, _exc_summary(exc))
        return _err_redirect(
            "as_unreachable", retry_source_id=source_id, origin=origin, source_id=source_id, session_id=chat_session
        )
    except OAuthTokenError as exc:
        # Operator-facing detail goes to the server log ONLY. The browser
        # redirect gets a fixed message: the exception text can carry the
        # AS's raw error body (`_raise_as_error`'s `resp.text` fallback) —
        # externally controlled content that must not be replayed into a
        # user-facing query string (RBAC review on PR 2).
        logger.warning("mcp oauth token exchange failed for source=%s: %s", source_id, _exc_summary(exc))
        return _err_redirect(
            "token_exchange_failed",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=chat_session,
        )
    except SSRFRejected as exc:
        # The token endpoint resolved to a blocked address (DNS changed since
        # registration, or a misconfigured manual entry) — still a friendly
        # landing, not a raw 500 (Devin Review on #1130).
        logger.warning("mcp oauth token exchange SSRF-rejected for source=%s: %s", source_id, _exc_summary(exc))
        return _err_redirect(
            "as_address_rejected",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=chat_session,
        )

    expires_at = None
    if token_set.expires_in:
        expires_at = datetime.now(UTC) + timedelta(seconds=token_set.expires_in)
    try:
        mcp_user_oauth_tokens_repo().upsert(
            source_id,
            user["id"],
            token_set.access_token,
            refresh_token=token_set.refresh_token,
            expires_at=expires_at,
            scopes=token_set.scopes,
            reconnected=True,
        )
    except VaultKeyNotConfiguredError:
        return _err_redirect(
            "vault_key_not_configured",
            retry_source_id=source_id,
            origin=origin,
            source_id=source_id,
            session_id=chat_session,
        )

    _audit(user["id"], "mcp_oauth.connect", f"mcp_source:{source_id}")
    from app.services.mcp_member_access import discover_after_connect

    await discover_after_connect(source_id, user["id"])
    if origin == "chat" and chat_session:
        attached = "&attached=1" if _attach_to_chat_agent(chat_session, user, source_id) else ""
        return RedirectResponse(
            url=f"{_chat_path(chat_session)}&connected={quote(source_id, safe='')}{attached}", status_code=303
        )
    if origin == "admin":
        return RedirectResponse(url=f"/admin/mcp-sources/{quote(source_id)}?connected=1", status_code=303)
    if origin == "library":
        return RedirectResponse(url=f"{_library_panel_path(source_id)}&connected={quote(source_id)}", status_code=303)
    if origin == "home":
        return RedirectResponse(url="/dashboard", status_code=303)
    return RedirectResponse(url=f"/settings/connections?connected={quote(source_id)}", status_code=303)


def _chat_path(session_id: str) -> str:
    from app.services.chat_connections import conversation_path

    return conversation_path(session_id)


def _chat_return_allowed(session_id: str, user: dict) -> bool:
    if not session_id:
        return False
    from app.services.chat_connections import chat_context
    from src.agent_chat_setup.switch import available

    return available() and chat_context(session_id, user) is not None


def _attach_to_chat_agent(session_id: str, user: dict, source_id: str) -> bool:
    from app.services.chat_connections import attach, chat_context

    context = chat_context(session_id, user)
    if context is None:
        return False
    try:
        return attach(context, source_id)
    except HTTPException:
        logger.info("chat connect: %s not attached to the agent of %s", source_id, session_id)
        return False


def _login_return_path(state: str | None) -> str:
    if state:
        try:
            peek = verify_connect_state(state)
        except ConnectStateInvalid:
            return "/settings/connections"
        if peek["origin"] == "chat" and peek["session_id"]:
            return _chat_path(peek["session_id"])
        if peek["origin"] == "admin" and peek["source_id"]:
            return f"/admin/mcp-sources/{quote(peek['source_id'], safe='')}"
        if peek["origin"] == "library" and peek["source_id"]:
            return _library_panel_path(peek["source_id"])
        if peek["origin"] == "home":
            return "/dashboard"
    return "/settings/connections"


def _library_panel_path(source_id: str) -> str:
    from app.services.per_user_connections import library_connection_href

    return library_connection_href(source_id)


def _return_origin(origin: str, user: dict) -> str:
    from app.auth.access import is_admin_session

    if origin == "admin" and not is_admin_session(user):
        return "connections"
    return origin


@router.delete("/sources/{source_id}/oauth/connection", status_code=204)
async def disconnect_oauth(
    source_id: str,
    user: dict = Depends(get_current_user),
):
    """Drop the caller's OAuth connection for ``source_id``.

    ``deny_principal`` + ``_require_source_grant`` — same human-only,
    grant-gated contract as authorize. Best-effort RFC 7009 revocation is
    deferred to spec §7 PR 3: schema v109 does not persist a
    ``revocation_endpoint`` for the stored authorization server (only
    ``authorization_endpoint``/``token_endpoint`` — see the design doc's §1
    table), so there is no endpoint to safely call without guessing a URL
    shape. This mirrors ``…/my-secret`` DELETE, which also only ever drops
    the local credential row (the upstream token still needs to be revoked
    by the user in the upstream system if they want it fully dead).
    """
    from app.api.admin_mcp import _require_oauth_source
    from app.api.mcp_user_secrets import _require_source_grant

    deny_principal(user)
    src = _get_source_or_404(source_id)
    _require_oauth_source(src)
    try:
        _require_source_grant(source_id, user)
    except HTTPException:
        # Deleting YOUR OWN stored credential must not require a live tool
        # grant: a user whose access was revoked still sees their connection
        # card and must be able to clean it up — no upstream call, no data
        # beyond their own row (Devin Review on #1167).
        if mcp_user_oauth_tokens_repo().get(source_id, user["id"]) is None:
            raise
    mcp_user_oauth_tokens_repo().delete(source_id, user["id"])
    from src.artifacts.prepared_numbers import source_disconnected

    await asyncio.to_thread(source_disconnected, str(user["id"]), source_id)
    _audit(user["id"], "mcp_oauth.disconnect", f"mcp_source:{source_id}")
