"""Agnes Streamable-HTTP MCP server — OAuth 2.1 transport.

Mounted at /api/mcp/http in app/main.py.  Exposes the same tools as the
SSE MCP server (mcp_http.py) but over the modern Streamable-HTTP transport
that remote MCP connectors (Claude Desktop, Claude.ai, Cursor, Cline, …)
prefer, protected by native OAuth 2.1 + PKCE.

The SSE app continues to live at /api/mcp/sse for Cowork back-compat —
this module does NOT replace it.

Authentication path (primary — OAuth 2.1)
-----------------------------------------
1. MCP client discovers  GET /.well-known/oauth-protected-resource
   which points to the authorization server at /api/mcp/http.
2. Client registers via POST /api/mcp/http/register (RFC 7591).
3. User browser is redirected through /api/mcp/oauth/consent (our
   bridge, mounted by main.py) which checks the Agnes session and shows
   a consent screen before minting a short-lived authorization code.
4. Client exchanges code for a JWT at POST /api/mcp/http/token.
5. All subsequent MCP requests carry  Authorization: Bearer <JWT>.
   The JWT is a standard Agnes session JWT — resolve_token_to_user
   accepts it and all RBAC applies unchanged.

Second accepted credential — a plain Agnes PAT
----------------------------------------------
``Authorization: Bearer <PAT>`` also authenticates here, so the credential
the ``/mcp-connect`` page issues works on BOTH HTTP transports rather than
only on SSE (where it always did). The check lives in the SDK's verifier
seam — ``AgnesMCPOAuthProvider.load_access_token`` → ``_access_token_from_
pat`` in app/auth/mcp_oauth.py — and runs only AFTER the OAuth store misses,
so OAuth issuance, expiry and RFC 7009 revocation are unaffected. It accepts
``typ="pat"`` and nothing else; that function documents why the line is drawn
there (a session JWT, including an OAuth token this server itself minted, must
not ride in on it).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import os
import re
from collections import deque
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any
from urllib.parse import unquote, unquote_to_bytes, urlencode

from mcp.server.auth.handlers.revoke import RevocationHandler, RevocationRequest
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.mcp.client_name_capture import McpClientNameCapture
from app.api.mcp.foundation_tools import (
    MCP_MAX_REQUEST_BODY_SIZE,
    SERVER_INSTRUCTIONS,
    attach_server_instructions,
    register_foundation_tools,
)
from app.api.mcp.native_skills import register_native_skills
from app.auth.mcp_edge_identity import (
    MAX_ASSERTION_BYTES,
    EdgeAssertionError,
    EdgeIdentity,
    NoActiveAccount,
    audit_refusal,
    is_edge_client,
    mint_edge_token,
    reported_client_ip,
    user_for_claims,
    verify_assertion,
)
from app.auth.mcp_edge_identity import STATE_KEY as EDGE_STATE_KEY
from app.auth.mcp_edge_identity import active_config as edge_active_config
from app.auth.mcp_oauth import MCP_OAUTH_DEFAULT_SCOPES, AgnesMCPOAuthProvider
from app.auth.public_url import (
    alias_hosts,
    alias_public_base_url,
    mcp_issuer_url,
    mcp_resource_url,
    pinned_public_base_url,
    public_base_url,
)
from app.middleware.single_response import SingleResponseMiddleware
from src.mcp_tooling import brand_tool_listing, surface_tool_failure_reasons

logger = logging.getLogger(__name__)

_BASE = os.environ.get("AGNES_MCP_INTERNAL_URL", "http://localhost:8000").rstrip("/")


@contextlib.asynccontextmanager
async def streamable_session_manager_lifespan(app) -> AsyncIterator[None]:
    """Run the streamable MCP session manager for the lifetime of the app.

    Wire this into the main app lifespan (``async with …(app): yield``).
    Starlette does NOT run a mounted sub-app's lifespan, so without this the
    streamable endpoint raises "Task group is not initialized" on the first
    request.

    The FastMCP instance is read from ``app.state`` (set by create_app when
    the streamable app is mounted), never a module global — each app gets its
    own instance, so the SDK's "session_manager.run() once per instance" rule
    holds across repeated create_app() calls in tests. No-op if the streamable
    app was never mounted.
    """
    mcp = getattr(app.state, "mcp_streamable_instance", None)
    if mcp is None:
        yield
        return
    # The SDK's StreamableHTTPSessionManager.run() may be called at most once
    # per instance (and the mounted ASGI app captures that single manager, so
    # it can't be swapped). A real process enters the lifespan exactly once;
    # only tests re-enter it on the same app singleton to simulate a restart.
    # Guard so the second entry is a no-op rather than a hard RuntimeError.
    if getattr(mcp, "_agnes_session_manager_started", False):
        yield
        return
    mcp._agnes_session_manager_started = True
    async with mcp.session_manager.run():
        yield


def _headers() -> dict[str, str]:
    """Forward the caller's verified OAuth access token to Agnes self-calls.

    The SDK's auth middleware authenticates the bearer token and exposes the
    resulting ``AccessToken`` via ``get_access_token()``.  Its ``.token`` is
    the raw JWT minted by ``exchange_authorization_code`` — a standard Agnes
    session JWT that ``resolve_token_to_user`` accepts unchanged.
    """
    access = get_access_token()
    if access is None or not access.token:
        raise RuntimeError("No authentication token in current MCP context")
    return {"Authorization": f"Bearer {access.token}"}


def _transport_label() -> str:
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

    access = get_access_token()
    client_id = getattr(access, "client_id", None)
    if client_id == NATIVE_SANDBOX_BROKER_CLIENT_ID:
        return "native"
    if is_edge_client(client_id):
        return "edge"
    return "mcp_streamable"


def _admin_reads_only() -> bool:
    from app.auth.admin_gate import chat_admin_reads_open
    from app.auth.jwt import verify_token
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

    access = get_access_token()
    if access is None or not access.token or getattr(access, "client_id", None) != NATIVE_SANDBOX_BROKER_CLIENT_ID:
        return False
    return chat_admin_reads_open(verify_token(access.token), "GET")


def _admin_gate_closed() -> bool:
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

    access = get_access_token()
    client_id = getattr(access, "client_id", None)
    return client_id == NATIVE_SANDBOX_BROKER_CLIENT_ID and not _admin_reads_only()


class _EdgeIdentityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        state = getattr(app, "state", None)
        if state is not None:
            self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cfg = edge_active_config()
        if cfg is None:
            await self.app(scope, receive, send)
            return
        wanted = cfg.header.lower().encode("latin-1")
        assertions = [v for k, v in scope["headers"] if k.lower() == wanted]
        if not assertions:
            await self.app(scope, receive, send)
            return
        from starlette.concurrency import run_in_threadpool
        from starlette.responses import JSONResponse

        request_id_header = cfg.request_id_header.lower().encode("latin-1")
        request_id = next(
            (v.decode("latin-1") for k, v in scope["headers"] if request_id_header and k.lower() == request_id_header),
            "",
        )[:128]
        client_ip = reported_client_ip(scope["headers"], cfg)

        async def refuse(reason: str, subject: str, error: str, status_code: int, email: str = "") -> None:
            logger.warning("edge identity refused: %s", reason)
            await run_in_threadpool(audit_refusal, scope, reason, subject, request_id, client_ip, email)
            await JSONResponse({"error": error}, status_code=status_code)(scope, receive, send)

        if len(assertions) > 1 or len(assertions[0]) > MAX_ASSERTION_BYTES:
            await refuse("malformed_header", "", "invalid_edge_assertion", 401)
            return
        try:
            claims = await run_in_threadpool(verify_assertion, assertions[0].decode("latin-1").strip(), cfg)
        except EdgeAssertionError as exc:
            await refuse(str(exc), "", "invalid_edge_assertion", 401)
            return
        if claims is None:
            await self.app(scope, receive, send)
            return
        try:
            user = await run_in_threadpool(user_for_claims, claims, cfg)
        except NoActiveAccount as exc:
            await refuse(
                str(exc),
                str(claims["sub"])[:256],
                "no_active_account",
                403,
                str(claims["email"]).strip().lower()[:320],
            )
            return
        token = await run_in_threadpool(mint_edge_token, user)
        headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"authorization"]
        headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))
        state = dict(scope.get("state") or {})
        state[EDGE_STATE_KEY] = EdgeIdentity(
            subject=str(claims["sub"]),
            email=str(claims["email"]),
            user_id=user["id"],
            request_id=request_id,
            client_ip=client_ip,
        )
        await self.app({**scope, "headers": headers, "state": state}, receive, send)


def _current_caller_id() -> str | None:
    """Resolve the current request's caller user id from the verified access
    token, for passthrough tools to forward per-user identity into
    ``call_tool_async``. Returns None when unresolvable (no token / bad token)
    — the passthrough then fails closed for a ``scope='per_user'`` source
    rather than borrowing the shared credential.

    The token here is a standard Agnes session JWT (already signature-verified
    by the SDK's token verifier before any tool runs), whose ``sub`` claim is
    the user id. We decode it locally rather than hitting the system DB —
    ``mcp_streamable`` is intentionally free of raw system-DB callers
    (backend-split ratchet), and a JWT decode needs no backend.
    """
    access = get_access_token()
    if access is None or not access.token:
        return None
    try:
        from app.auth.jwt import verify_token

        payload = verify_token(access.token) or {}
    except Exception:
        logger.exception("Streamable MCP: caller id resolution failed")
        return None
    sub = getattr(access, "subject", None) or payload.get("sub")
    return str(sub) if sub else None


def _current_chat_session_id() -> str | None:
    access = get_access_token()
    if access is None or not access.token:
        return None
    try:
        from app.auth.jwt import verify_token

        session_id = (verify_token(access.token) or {}).get("chat_session_id")
    except Exception:
        logger.debug("Streamable MCP: chat session resolution failed", exc_info=True)
        return None
    return session_id if isinstance(session_id, str) and session_id else None


def _current_chat_turn_id() -> str | None:
    session_id = _current_chat_session_id()
    if session_id is None:
        return None
    try:
        from app.chat.session_status import read_executing_turn

        return read_executing_turn(session_id)
    except Exception:
        logger.debug("Streamable MCP: chat turn resolution failed", exc_info=True)
        return None


def _current_caller_agent_id() -> str | None:
    """The agent the current tool call runs for, for the agent credential
    vault — ``None`` for every ordinary MCP client.

    Only a token minted server-side for a chat session carries a
    ``chat_session_id`` claim: the broker mints one for a passthrough agent's owner. Resolution goes through the one
    shared helper (``app.api.mcp_policy.credential_agent_id``) the REST
    passthrough uses, which also requires the token's subject to own the
    session's agent. The subject is the verified access token's, like
    ``_current_caller_id``: after an account merge the stored token row names
    the surviving account while the JWT still names the merged one.
    """
    access = get_access_token()
    if access is None or not access.token:
        return None
    try:
        from app.auth.jwt import verify_token

        payload = verify_token(access.token) or {}
    except Exception:
        logger.exception("Streamable MCP: caller agent resolution failed")
        return None
    session_id = payload.get("chat_session_id")
    if not session_id or payload.get("typ") == "agent_session":
        return None
    sub = getattr(access, "subject", None) or payload.get("sub")
    if not sub:
        return None
    from app.api.mcp_policy import credential_agent_id

    return credential_agent_id(str(sub), chat_session_id=str(session_id))


def _current_passthrough_caller() -> object | None:
    access = get_access_token()
    if access is None or not access.token:
        return None
    try:
        from app.auth.jwt import verify_token

        payload = verify_token(access.token) or {}
        if payload.get("typ") != "agent_session" and not payload.get("chat_session_id"):
            sub = getattr(access, "subject", None) or payload.get("sub")
            return str(sub) if sub else None
        from app.auth.pat_resolver import resolve_token_to_user
        from app.auth.session_principal import AgentPrincipal, PRINCIPAL_TYPES

        principal, _ = resolve_token_to_user(None, access.token)
    except Exception:
        logger.exception("Streamable MCP: passthrough caller resolution failed")
        return None
    if isinstance(principal, PRINCIPAL_TYPES):
        return principal
    if payload.get("typ") == "agent_session":
        return principal if isinstance(principal, AgentPrincipal) else None
    from src.source_access.principal import read_actor

    if isinstance(principal, dict) and read_actor(principal) is not None:
        return principal
    sub = getattr(access, "subject", None) or payload.get("sub")
    return str(sub) if principal is not None and sub else None


def _caller_may_remember() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.chat import user_memory

    return user_memory.caller_may_remember(f"Bearer {access.token}")


def _caller_may_search_conversations() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.chat import user_memory

    return user_memory.caller_may_search_conversations(f"Bearer {access.token}")


def _caller_may_read_repository() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.api.knowledge_repository import caller_may_read_repository

    return caller_may_read_repository(access.token)


def _caller_has_shared_notes() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.api.shared_knowledge import caller_has_shared_notes

    return caller_has_shared_notes(access.token)


def _caller_in_chat_session() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.chat.artifact_delegation_guard import token_is_chat_session_without_agent_ask

    return token_is_chat_session_without_agent_ask(access.token)


def _oauth_client_registration_options() -> ClientRegistrationOptions:
    return ClientRegistrationOptions(enabled=True, valid_scopes=["read"], default_scopes=list(MCP_OAUTH_DEFAULT_SCOPES))


def _oauth_revocation_options() -> RevocationOptions:
    return RevocationOptions(enabled=True)


class _PublicClientRevocationRequest(RevocationRequest):
    """RFC 7009 §2.1 revocation request with ``client_secret`` truly optional.

    The SDK model declares ``client_secret: str | None`` with no default —
    pydantic v2 reads that as required-but-nullable — so a public client
    (``token_endpoint_auth_method='none'``: Claude Code, VS Code, claude.ai)
    posting ``token=…&client_id=…`` is rejected 400 "client_secret: Field
    required" before revocation runs, and its tokens live out their full TTL.
    Still broken upstream as of mcp 2.0.0.
    """

    client_secret: str | None = None


class _PublicClientRevocationHandler(RevocationHandler):
    provider: AgnesMCPOAuthProvider

    async def handle(self, request: Request) -> Response:
        from collections.abc import Awaitable
        from functools import partial

        from mcp.server.auth.errors import stringify_pydantic_error
        from mcp.server.auth.handlers.revoke import RevocationErrorResponse
        from mcp.server.auth.json_response import PydanticJSONResponse
        from mcp.server.auth.middleware.client_auth import AuthenticationError
        from mcp.server.auth.provider import AccessToken, RefreshToken
        from pydantic import ValidationError

        try:
            client = await self.client_authenticator.authenticate_request(request)
        except AuthenticationError as e:
            return PydanticJSONResponse(
                status_code=401,
                content=RevocationErrorResponse(
                    error="unauthorized_client",
                    error_description=e.message,
                ),
            )

        try:
            form_data = await request.form()
            revocation_request = _PublicClientRevocationRequest.model_validate(dict(form_data))
        except ValidationError as e:
            return PydanticJSONResponse(
                status_code=400,
                content=RevocationErrorResponse(
                    error="invalid_request",
                    error_description=stringify_pydantic_error(e),
                ),
            )

        loaders: list[Callable[[str], Awaitable[AccessToken | RefreshToken | None]]] = [
            self.provider.load_access_token_for_revocation,
            partial(self.provider.load_refresh_token_for_revocation, client),
        ]
        if revocation_request.token_type_hint == "refresh_token":
            loaders = list(reversed(loaders))

        token: AccessToken | RefreshToken | None = None
        for loader in loaders:
            token = await loader(revocation_request.token)
            if token is not None:
                break

        # Unknown token → still 200, per RFC 7009 §2.2.
        if token and token.client_id == client.client_id:
            await self.provider.revoke_token(token)

        return Response(status_code=200, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _patch_revocation_route_for_public_clients(app: Starlette, provider: AgnesMCPOAuthProvider) -> None:
    """Swap the SDK's /revoke endpoint for the public-client-aware handler.

    Route-level (not a middleware layer): the fix changes request validation,
    so the clean seam is the handler itself. If an SDK bump moves the route
    and the patch stops applying, the handshake test asserting a 200
    public-client revoke catches it.
    """
    from mcp.server.auth.middleware.client_auth import ClientAuthenticator
    from mcp.server.auth.routes import REVOCATION_PATH, cors_middleware
    from starlette.routing import Route

    handler = _PublicClientRevocationHandler(provider, ClientAuthenticator(provider))
    routes = app.router.routes
    for i, route in enumerate(routes):
        if isinstance(route, Route) and route.path == REVOCATION_PATH:
            routes[i] = Route(
                REVOCATION_PATH,
                endpoint=cors_middleware(handler.handle, ["POST", "OPTIONS"]),
                methods=["POST", "OPTIONS"],
            )
            return
    logger.error("Streamable MCP: /revoke route not found — public-client token revocation patch not applied")


_OAUTH_FORM_BODY_LIMIT = 65536
_OAUTH_REFUSAL_BODY_LIMIT = 4096


def _basic_auth_client_id(headers: list[tuple[bytes, bytes]]) -> str | None:
    for name, value in headers:
        if name.lower() != b"authorization":
            continue
        raw = value.decode("latin-1")
        if not raw.startswith("Basic "):
            return None
        try:
            decoded = base64.b64decode(raw[6:].strip(), validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            return None
        client_id, separator, _ = decoded.partition(":")
        return unquote(client_id) if separator and client_id else None
    return None


def _form_has_field(body: bytes, field: bytes) -> bool:
    return any(unquote_to_bytes(part.split(b"=", 1)[0].replace(b"+", b" ")) == field for part in body.split(b"&"))


def _is_form_body(headers: list[tuple[bytes, bytes]]) -> bool:
    for name, value in headers:
        if name.lower() == b"content-type":
            return value.split(b";", 1)[0].strip().lower() == b"application/x-www-form-urlencoded"
    return False


def _with_basic_auth_client_id(app: ASGIApp) -> ASGIApp:
    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        headers = list(scope.get("headers") or [])
        client_id = _basic_auth_client_id(headers) if scope.get("method") == "POST" else None
        if client_id is None or not _is_form_body(headers):
            await app(scope, receive, send)
            return

        messages: deque[Any] = deque()
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.disconnect":
                break
            size += len(message.get("body", b""))
            if not message.get("more_body", False) or size > _OAUTH_FORM_BODY_LIMIT:
                break

        last = messages[-1]
        complete = last["type"] != "http.disconnect" and not last.get("more_body", False)
        if complete and size <= _OAUTH_FORM_BODY_LIMIT:
            body = b"".join(m.get("body", b"") for m in messages)
            if not _form_has_field(body, b"client_id"):
                body = body + (b"&" if body else b"") + urlencode({"client_id": client_id}).encode("ascii")
                messages = deque([{**last, "body": body, "more_body": False}])
                headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode("ascii")))
                scope = {**scope, "headers": headers}

        async def replay() -> Any:
            if messages:
                return messages.popleft()
            return await receive()

        await app(scope, replay, send)

    return wrapped


def _log_oauth_refusal(path: str, status: int, body: bytes, scope: Scope) -> None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    user_agent = next(
        (v.decode("latin-1") for k, v in scope.get("headers") or [] if k.lower() == b"user-agent"),
        "",
    )
    logger.warning(
        "MCP OAuth %s refused with %s: error=%r description=%r user_agent=%r",
        path,
        status,
        str(payload.get("error", ""))[:100],
        str(payload.get("error_description", ""))[:500],
        user_agent[:200],
    )


def _log_oauth_refusals(app: ASGIApp, path: str) -> ASGIApp:
    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        status = 0
        captured = bytearray()

        async def capture(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body" and status >= 400:
                if len(captured) < _OAUTH_REFUSAL_BODY_LIMIT:
                    captured.extend(message.get("body", b""))
                if not message.get("more_body", False):
                    _log_oauth_refusal(path, status, bytes(captured), scope)
            await send(message)

        await app(scope, receive, capture)

    return wrapped


def _accept_basic_auth_client_id_and_log_refusals(app: Starlette) -> None:
    from mcp.server.auth.routes import REGISTRATION_PATH, REVOCATION_PATH, TOKEN_PATH
    from starlette.routing import Route

    patched = set()
    for route in app.router.routes:
        if not isinstance(route, Route):
            continue
        if route.path in (TOKEN_PATH, REVOCATION_PATH):
            route.app = _log_oauth_refusals(_with_basic_auth_client_id(route.app), route.path)
            patched.add(route.path)
        elif route.path == REGISTRATION_PATH:
            route.app = _log_oauth_refusals(route.app, route.path)
            patched.add(route.path)
    missing = {TOKEN_PATH, REVOCATION_PATH, REGISTRATION_PATH} - patched
    if missing:
        logger.error("Streamable MCP: OAuth routes not found, Basic-auth client_id patch not applied: %s", missing)


def _oauth_metadata_for_request(request: Request):
    """Build OAuth AS + protected-resource metadata for the incoming host.

    The issuer — and therefore every AS endpoint URL — is always the
    canonical public origin; login, consent and token exchange only exist
    there. The protected resource's ``resource`` value is the one exception:
    it follows the dialled host when (and only when) that host is the
    configured ``DOMAIN_ALIAS`` (see ``mcp_resource_url``), so a connector
    still configured with a legacy hostname keeps discovering itself under
    the URL it was set up with.
    """
    from urllib.parse import urlparse

    from mcp.server.auth.routes import build_metadata, build_resource_metadata_url
    from mcp.shared.auth import ProtectedResourceMetadata

    issuer = AnyHttpUrl(mcp_issuer_url(request=request))
    as_metadata = build_metadata(
        issuer_url=issuer,
        service_documentation_url=None,
        client_registration_options=_oauth_client_registration_options(),
        revocation_options=_oauth_revocation_options(),
    )
    # RFC 8252: public clients (VS Code, native apps) use
    # token_endpoint_auth_method=none. build_metadata() hardcodes only
    # confidential auth methods — extend the list so VS Code's discovery
    # check passes and it proceeds with Dynamic Client Registration instead
    # of showing the manual client-ID dialog.
    _supported = list(as_metadata.token_endpoint_auth_methods_supported or [])
    if "none" not in _supported:
        as_metadata.token_endpoint_auth_methods_supported = _supported + ["none"]
    # Same RFC 8252 rationale for revocation: /revoke accepts public clients
    # (see _PublicClientRevocationHandler), so advertise 'none' there too.
    if as_metadata.revocation_endpoint:
        _rev_supported = list(as_metadata.revocation_endpoint_auth_methods_supported or [])
        if "none" not in _rev_supported:
            as_metadata.revocation_endpoint_auth_methods_supported = _rev_supported + ["none"]

    pr_metadata = ProtectedResourceMetadata(
        resource=AnyHttpUrl(mcp_resource_url(request=request)),
        authorization_servers=[issuer],
        scopes_supported=["read"],
        resource_name="Agnes",
    )
    pr_path = urlparse(str(build_resource_metadata_url(issuer))).path
    return as_metadata, pr_metadata, pr_path


_MCP_OAUTH_PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource/api/mcp/http"


def _mcp_oauth_discovery_routes() -> list:
    """Return root-level OAuth discovery routes (RFC 8414 + RFC 9728).

    The streamable sub-app already serves these relative to its mount at
    ``/api/mcp/http``, but standards-compliant MCP clients probe the origin
    root — ``GET https://host/.well-known/oauth-authorization-server`` and
    ``GET https://host/.well-known/oauth-protected-resource/api/mcp/http`` —
    so we publish identical documents there too. Endpoint URLs inside the
    documents are derived from the request host when ``AGNES_BASE_URL`` /
    ``SERVER_URL`` are unset, so production behind a TLS proxy advertises the
    public connector URL without requiring a separate env var.

    When a ``DOMAIN_ALIAS`` host is configured and dialled, the
    protected-resource document's ``resource`` follows THAT host instead
    (see ``_oauth_metadata_for_request`` / ``mcp_resource_url``); the AS
    document — issuer and every endpoint below — stays on the canonical host
    regardless of which hostname served the request.

    Because the authorization-server issuer carries a path component
    (``/api/mcp/http``), RFC 8414 §3 says a compliant client builds the
    metadata URL by inserting the well-known segment *between host and path*:
    ``/.well-known/oauth-authorization-server/api/mcp/http``. Lenient clients
    (Claude) fall back to the bare root document, but stricter ones (Cursor,
    GitHub Copilot, ChatGPT web) probe only the path-aware location and 404 →
    they never discover the authorize/token/register endpoints and surface
    "authentication required" before OAuth can even start. We therefore serve
    the *same* AS document at the path-aware ``oauth-authorization-server`` and
    OpenID-Connect ``openid-configuration`` locations as well. The root
    protected-resource document already uses the path-aware form, so no
    sibling is needed there.
    """
    from mcp.server.auth.handlers.metadata import (
        MetadataHandler,
        ProtectedResourceMetadataHandler,
    )
    from starlette.routing import Route

    async def oauth_authorization_server(request: Request):
        as_metadata, _, _ = _oauth_metadata_for_request(request)
        return await MetadataHandler(as_metadata).handle(request)

    async def oauth_protected_resource(request: Request):
        _, pr_metadata, _ = _oauth_metadata_for_request(request)
        return await ProtectedResourceMetadataHandler(pr_metadata).handle(request)

    # The AS document is published at the bare root *and* at the path-aware
    # RFC 8414 / OIDC locations that carry the issuer's ``/api/mcp/http`` path
    # suffix, so strict clients (Cursor, Copilot, ChatGPT web) discover it.
    as_paths = [
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/api/mcp/http",
        "/.well-known/openid-configuration",
        "/.well-known/openid-configuration/api/mcp/http",
    ]
    routes = [Route(p, endpoint=oauth_authorization_server, methods=["GET", "OPTIONS"]) for p in as_paths]
    routes.append(
        Route(
            _MCP_OAUTH_PROTECTED_RESOURCE_PATH,
            endpoint=oauth_protected_resource,
            methods=["GET", "OPTIONS"],
        )
    )
    return routes


class _ServeStreamableAtMountRootMiddleware:
    """Serve the streamable MCP endpoint at the sub-app's mount root.

    FastMCP routes the streamable transport at its internal ``/mcp`` path, so
    after mounting at ``/api/mcp/http`` the JSON-RPC endpoint physically lives
    at ``/api/mcp/http/mcp`` — but the advertised connector URL (and the OAuth
    ``resource``) is the mount itself. Clients POST to the URL they were given
    verbatim, hit a 404, and surface it as "MCP endpoint not found" right
    after a successful OAuth. Rewrite mount-root requests to the transport
    path; ``/api/mcp/http/mcp`` keeps working unchanged.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            # Starlette's Mount keeps the full URL in scope["path"] and records
            # the mount prefix in root_path — compare the mount-relative part.
            root_path = scope.get("root_path", "")
            route_path = scope.get("path", "")
            route_path = route_path.removeprefix(root_path)
            if route_path in ("", "/"):
                new_path = f"{root_path}/mcp"
                scope = {**scope, "path": new_path, "raw_path": new_path.encode()}
        await self._app(scope, receive, send)


def mount_root_route(streamable_app: ASGIApp, mount_path: str = "/api/mcp/http"):
    """Exact-path route for the bare (slash-less) advertised connector URL.

    Starlette's ``Mount`` only matches ``<mount>/…`` — the bare URL, which is
    exactly what users paste into their MCP client, falls through to the next
    matching route: the broader SSE mount at ``/api/mcp``, whose router 404s
    it once auth passes. Forward it into the streamable app as a mount-root
    request so ``_ServeStreamableAtMountRootMiddleware`` lands it on the
    transport path. Register this on the main app next to the mount.
    """
    from starlette.routing import Route

    class _ForwardToStreamable:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            path = f"{mount_path}/"
            await streamable_app(
                {
                    **scope,
                    "path": path,
                    "raw_path": path.encode(),
                    "root_path": mount_path,
                    # Mirror Starlette's Mount: pin app_root_path to the
                    # top-level app root, else Request.base_url absorbs the
                    # connector mount path and the WWW-Authenticate
                    # resource_metadata URL comes out doubled.
                    "app_root_path": scope.get("app_root_path", scope.get("root_path", "")),
                },
                receive,
                send,
            )

    return Route(mount_path, endpoint=_ForwardToStreamable(), methods=["GET", "POST", "DELETE", "OPTIONS"])


_SDK_AUTH_REQUIRED = 'Bearer error="invalid_token", error_description="Authentication required"'
_AUTH_REQUIRED_DESCRIPTION = "Authentication required. Use a personal access token (PAT) or an MCP OAuth access token."
_AUTH_REQUIRED_BODY = json.dumps({"error": "invalid_token", "error_description": _AUTH_REQUIRED_DESCRIPTION}).encode()


class _McpOAuthChallengeMiddleware:
    """Rewrite ``WWW-Authenticate`` resource_metadata for the dialled host.

    Two independent jobs share this one rewrite site, since both need the
    same string surgery on the same header:

    1. Unpinned proxy fix (original): the MCP SDK pins ``resource_metadata``
       at app-build time from ``AuthSettings.issuer_url``. When neither
       ``AGNES_BASE_URL`` nor ``SERVER_URL`` is set, that defaults to
       ``http://localhost:8000`` even though clients reach us at the public
       host — so when unpinned, derive the URL from the incoming ASGI scope.
    2. Alias-aware challenge (domain move): when pinned AND the request was
       dialled at the configured ``DOMAIN_ALIAS`` host, the challenge must
       point at THAT host's protected-resource document — a client
       configured with the legacy hostname must not be handed a
       ``resource_metadata`` URL for a host it never asked about.

    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        origin: str | None
        if pinned_public_base_url() is None:
            origin = public_base_url(request=request)
        else:
            origin = alias_public_base_url(request=request)
        correct_metadata_url = f"{origin}{_MCP_OAUTH_PROTECTED_RESOURCE_PATH}" if origin is not None else None
        add_auth_hint = False

        async def send_wrapper(message: Message) -> None:
            nonlocal add_auth_hint
            if message["type"] == "http.response.start":
                headers = []
                for name, value in message.get("headers", []):
                    if name.lower() == b"www-authenticate":
                        challenge = value.decode("latin-1")
                        if message["status"] == 401 and challenge.startswith(_SDK_AUTH_REQUIRED):
                            add_auth_hint = True
                            challenge = challenge.replace("Authentication required", _AUTH_REQUIRED_DESCRIPTION, 1)
                        if correct_metadata_url is not None and "resource_metadata=" in challenge:
                            challenge = re.sub(
                                r'resource_metadata="[^"]*"',
                                f'resource_metadata="{correct_metadata_url}"',
                                challenge,
                            )
                        value = challenge.encode("latin-1")
                    headers.append((name, value))
                if add_auth_hint:
                    headers = [(name, value) for name, value in headers if name.lower() != b"content-length"]
                    headers.append((b"content-length", str(len(_AUTH_REQUIRED_BODY)).encode()))
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body" and add_auth_hint:
                if message.get("more_body", False):
                    return
                message = {**message, "body": _AUTH_REQUIRED_BODY}
            await send(message)

        await self.app(scope, receive, send_wrapper)


class _UnpinnedDiscoveryFromRequestMiddleware:
    _PATHS = ("/.well-known/oauth-authorization-server", _MCP_OAUTH_PROTECTED_RESOURCE_PATH)

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self._router = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and pinned_public_base_url() is None:
            root_path = scope.get("root_path", "")
            tail = scope["path"].removeprefix(root_path)
            if tail in self._PATHS:
                if self._router is None:
                    from mcp.server.auth.routes import cors_middleware
                    from starlette.routing import Route, Router

                    self._router = Router(
                        routes=[
                            Route(
                                r.path,
                                endpoint=cors_middleware(r.endpoint, ["GET", "OPTIONS"]),
                                methods=["GET", "OPTIONS"],
                            )
                            for r in _mcp_oauth_discovery_routes()
                        ]
                    )
                await self._router({**scope, "path": tail, "raw_path": tail.encode(), "root_path": ""}, receive, send)
                return
        await self._app(scope, receive, send)


class _PatchPublicClientDiscoveryMiddleware:
    """Append 'none' to the advertised auth-method lists in FastMCP's OAuth discovery.

    Patches both token_endpoint_auth_methods_supported and (when the endpoint
    is advertised) revocation_endpoint_auth_methods_supported.
    build_metadata() in the MCP SDK hardcodes only confidential auth methods.
    VS Code native MCP is a public client (method=none, no client_secret + PKCE)
    and skips Dynamic Client Registration when it doesn't see 'none' in this list.
    This middleware patches the JSON body served by the FastMCP sub-app's own
    /.well-known/oauth-authorization-server endpoint (distinct from the root-level
    route patched in _oauth_metadata_for_request).
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].endswith("/.well-known/oauth-authorization-server"):
            await self._app(scope, receive, send)
            return

        # Collect the response from the inner app then patch the body.
        response_started = False
        status_code = 200
        headers: list = []
        body_chunks: list[bytes] = []

        async def _patched_send(message):  # type: ignore[no-untyped-def]
            nonlocal response_started, status_code, headers
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = list(message.get("headers", []))
                return
            elif message["type"] == "http.response.body":
                body_chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    import json as _json

                    raw = b"".join(body_chunks)
                    try:
                        data = _json.loads(raw)
                        methods = data.get("token_endpoint_auth_methods_supported") or []
                        if "none" not in methods:
                            data["token_endpoint_auth_methods_supported"] = methods + ["none"]
                        if data.get("revocation_endpoint"):
                            rev_methods = data.get("revocation_endpoint_auth_methods_supported") or []
                            if "none" not in rev_methods:
                                data["revocation_endpoint_auth_methods_supported"] = rev_methods + ["none"]
                        patched = _json.dumps(data).encode()
                    except Exception:
                        patched = raw
                    new_headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
                    new_headers.append((b"content-length", str(len(patched)).encode()))
                    await send(
                        {
                            "type": "http.response.start",
                            "status": status_code,
                            "headers": new_headers,
                        }
                    )
                    await send({"type": "http.response.body", "body": patched, "more_body": False})
                return
            # Forward any other ASGI message types unchanged.
            await send(message)

        await self._app(scope, receive, _patched_send)


def _make_streamable_app() -> ASGIApp:
    """Build and return the Streamable-HTTP MCP ASGI app with OAuth 2.1."""
    # The MCP endpoint URL — clients paste this into their connector config.
    mcp_url = mcp_issuer_url()

    legacy_hosts = alias_hosts()
    if legacy_hosts:
        logger.info(
            "Streamable MCP: also serving the connector on legacy hostname(s) %s "
            "(DOMAIN_ALIAS) — the OAuth issuer stays %s",
            ", ".join(sorted(legacy_hosts)),
            mcp_url,
        )

    provider = AgnesMCPOAuthProvider()

    auth = AuthSettings(
        issuer_url=AnyHttpUrl(mcp_url),
        resource_server_url=AnyHttpUrl(mcp_url),
        validate_token_resource=False,
        client_registration_options=_oauth_client_registration_options(),
        revocation_options=_oauth_revocation_options(),
        required_scopes=["read"],
    )

    mcp = MCPServer(
        "Agnes",
        instructions=SERVER_INSTRUCTIONS,
        auth=auth,
        auth_server_provider=provider,
    )
    attach_server_instructions(mcp)
    surface_tool_failure_reasons(mcp)
    brand_tool_listing(mcp)

    # ── tools ─────────────────────────────────────────────────────────────
    # Shared with the SSE server (mcp_http.py) — see foundation_tools.py.
    register_foundation_tools(
        mcp, base_url=_BASE, headers_fn=_headers, transport="mcp_streamable", transport_fn=_transport_label
    )

    _register_dynamic_tools(mcp)
    register_native_skills(mcp, client_allowed=lambda: _transport_label() == "mcp_streamable")

    # Stash the FastMCP instance on the returned app's state so create_app can
    # lift it onto the main app and run its session manager in the lifespan.
    inner = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        max_request_body_size=MCP_MAX_REQUEST_BODY_SIZE,
    )
    inner.state.mcp_streamable_instance = mcp
    # Fix the SDK's /revoke for public clients (RFC 7009) before wrapping —
    # see _PublicClientRevocationHandler.
    _patch_revocation_route_for_public_clients(inner, provider)
    _accept_basic_auth_client_id_and_log_refusals(inner)
    # Layer 0: serve the MCP endpoint at the mount root — the URL clients
    # actually paste — not only at the SDK-internal /mcp sub-path.
    rooted = _ServeStreamableAtMountRootMiddleware(SingleResponseMiddleware(inner))
    # Layer 1: patch WWW-Authenticate resource_metadata for proxied deployments.
    wrapped = _McpOAuthChallengeMiddleware(rooted)
    # Layer 2: patch the FastMCP sub-app's own OAuth discovery to add 'none'
    # so VS Code native MCP proceeds with Dynamic Client Registration.
    patched = _PatchPublicClientDiscoveryMiddleware(wrapped)
    patched.state = inner.state  # type: ignore[attr-defined]
    discovery = _UnpinnedDiscoveryFromRequestMiddleware(patched)
    discovery.state = inner.state  # type: ignore[attr-defined]
    return _EdgeIdentityMiddleware(McpClientNameCapture(discovery))


def _caller_graph_disabled() -> bool:
    access = get_access_token()
    if access is None or not access.token:
        return False
    from app.auth.access import token_graph_disabled

    return token_graph_disabled(access.token)


def _caller_is_person() -> bool:
    from app.auth.agent_management import is_person_agent_token

    access = get_access_token()
    return access is not None and is_person_agent_token(access.token)


def _register_dynamic_tools(mcp: MCPServer) -> None:
    try:
        from app.api.mcp.tools_generator import install_passthrough, install_tool_call_audit
    except Exception:
        logger.exception("Streamable MCP: dynamic tool imports unavailable")
        return
    try:
        install_passthrough(
            mcp,
            caller_id_fn=_current_caller_id,
            caller_agent_fn=_current_caller_agent_id,
            caller_may_remember_fn=_caller_may_remember,
            caller_in_artifact_chat_fn=_caller_in_chat_session,
            admin_closed_fn=_admin_gate_closed,
            passthrough_caller_fn=_current_passthrough_caller,
            caller_graph_disabled_fn=_caller_graph_disabled,
            caller_may_search_fn=_caller_may_search_conversations,
            caller_may_read_repository_fn=_caller_may_read_repository,
            caller_has_shared_notes_fn=_caller_has_shared_notes,
            caller_is_person_fn=_caller_is_person,
            admin_reads_only_fn=_admin_reads_only,
            chat_session_fn=_current_chat_session_id,
        )
    except Exception:
        logger.exception("Streamable MCP: passthrough tool serving install failed")
    # F2c (audit-full-coverage plan, Task 5): one audit row per tool call,
    # shared with the SSE transport via the same wrapper — see its docstring.
    try:
        install_tool_call_audit(mcp, caller_id_fn=_current_passthrough_caller, chat_session_fn=_current_chat_session_id)
    except Exception:
        logger.exception("Streamable MCP: tool-call audit install failed")
    mcp.middleware.append(_mark_always_loaded_tools)

    def _read_only_hint(name: str) -> bool:
        tool = mcp._tool_manager.get_tool(name)
        if tool is not None:
            return getattr(getattr(tool, "annotations", None), "read_only_hint", None) is True
        from app.api.mcp.tools_generator import passthrough_catalog
        from app.auth.scoring_identity import passthrough_attested_read_only

        row = passthrough_catalog(lambda n: mcp._tool_manager.get_tool(n) is not None).serveable.get(name)
        return row is not None and passthrough_attested_read_only(row)

    def _scoring_tool_refusal(binding: Any, session_id: Any, name: str) -> str | None:
        from app.auth.scoring_identity import (
            REFUSAL_CODE,
            REFUSAL_DETAIL,
            ScoringAuthorityLost,
            checked_binding,
            tool_allowed,
        )
        from src.audit_helpers import log_safe
        from src.repositories import chat_session_repo

        try:
            session = chat_session_repo().get_session(session_id) if isinstance(session_id, str) else None
            checked_binding(session, binding)
        except ScoringAuthorityLost as lost:
            if lost.reason in ("session_closed", "binding_mismatch"):
                log_safe(
                    action="brain_score.authority_lost",
                    user_id=binding.initiator_user_id,
                    params={
                        "run": binding.run_id,
                        "attempt": binding.attempt_id,
                        "persona": binding.acting_user_id,
                        "reason": lost.reason,
                        "tool": name[:200],
                    },
                    result="denied",
                    client_kind="mcp",
                )
            return "scoring_authority_lost: This Brain Score attempt is no longer authorized."
        if tool_allowed(name, _read_only_hint(name)):
            return None
        log_safe(
            action="brain_score.request_refused",
            user_id=binding.initiator_user_id,
            params={
                "run": binding.run_id,
                "attempt": binding.attempt_id,
                "persona": binding.acting_user_id,
                "tool": name[:200],
            },
            result="denied",
            client_kind="mcp",
        )
        return f"{REFUSAL_CODE}: {REFUSAL_DETAIL}"

    async def _refuse_scoring_writes(ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        if getattr(ctx, "method", None) != "tools/call":
            return await call_next(ctx)
        access = get_access_token()
        if access is None or not access.token:
            return await call_next(ctx)
        from app.auth.jwt import verify_token
        from app.auth.scoring_identity import binding_from_claims

        claims = verify_token(access.token) or {}
        binding = binding_from_claims(claims)
        if binding is None:
            return await call_next(ctx)
        params = ctx.params if isinstance(ctx.params, Mapping) else {}
        name = params.get("name")
        refusal = await asyncio.to_thread(
            _scoring_tool_refusal, binding, claims.get("chat_session_id"), name if isinstance(name, str) else ""
        )
        if refusal is None:
            return await call_next(ctx)
        from mcp.types import CallToolResult, TextContent

        return CallToolResult(content=[TextContent(type="text", text=refusal)], is_error=True)

    mcp.middleware.append(_refuse_scoring_writes)


def _requested_surface(ctx: Any) -> str | None:
    from app.chat import tool_search

    try:
        headers = ctx.request.headers
    except Exception:
        return None
    value = headers.get(tool_search.SURFACE_HEADER) if headers is not None else None
    return value.strip().lower() if isinstance(value, str) else None


async def _mark_always_loaded_tools(ctx: Any, call_next: Callable[[Any], Any]) -> Any:
    result = await call_next(ctx)
    if getattr(ctx, "method", None) != "tools/list" or _transport_label() != "native":
        return result
    from app.chat import tool_search

    try:
        names = await asyncio.to_thread(tool_search.always_loaded_tool_names, _current_chat_session_id())
        marked = tool_search.mark_always_loaded(result, names)
        return tool_search.narrow_to_surface(marked, names, _requested_surface(ctx))
    except Exception:
        logger.exception("Streamable MCP: always-loaded tool marking failed; listing tools unmarked")
        return result
