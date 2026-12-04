from __future__ import annotations

import contextlib
import os
import threading

import httpx
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID
from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
from app.middleware.request_id import forward_request_id, preserve_error_body
from src.repositories import chat_session_repo

_MCP_STREAMABLE_PATH = "/api/mcp/http/"


def _mcp_internal_base() -> str:
    return os.environ.get("AGNES_MCP_INTERNAL_URL", "http://localhost:8000").rstrip("/")


_MCP_PROXY_TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0)
_MCP_ACCESS_TOKEN_TTL_SECONDS = 15 * 60
_MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS = 60
_MCP_SCOPES = ["read"]
_MCP_SCORING_KIND = "native-scoring-"
_mcp_token_cache: dict[str, tuple[str, int, str]] = {}
_mcp_token_cache_lock = threading.Lock()
_MCP_DROP_REQUEST_HEADERS = frozenset(
    {
        "authorization",
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "transfer-encoding",
        "upgrade",
        "te",
        "trailer",
        "proxy-authorization",
        "proxy-connection",
        "accept-encoding",
        "expect",
        "cookie",
        "x-api-key",
        "x-agnes-copilot-context",
        "x-agnes-gateway-turn",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-port",
        "forwarded",
        "x-real-ip",
    }
)
_MCP_DROP_RESPONSE_HEADERS = frozenset(
    {"content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive", "set-cookie"}
)


def _prune_mcp_token_cache(now: int) -> None:
    for stale in [sid for sid, entry in list(_mcp_token_cache.items()) if entry[1] <= now]:
        _mcp_token_cache.pop(stale, None)


def _cached_mcp_token(session_id: str, kind: str, user: dict, now: int) -> str | None:
    from app.auth.pat_resolver import session_revoked

    with _mcp_token_cache_lock:
        cached = _mcp_token_cache.get(session_id)
        if (
            cached
            and cached[2] == kind
            and cached[1] - _MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS > now
            and not session_revoked(user, cached[1] - _MCP_ACCESS_TOKEN_TTL_SECONDS)
        ):
            return cached[0]
        _prune_mcp_token_cache(now)
    return None


def _store_mcp_token(session_id: str, token: str, subject: str, expires_at: int, kind: str) -> None:
    from app.auth.public_url import mcp_issuer_url
    from src.repositories import oauth_clients_repo

    oauth_clients_repo().save_access_token(
        token=token,
        client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID,
        scopes=list(_MCP_SCOPES),
        expires_at=expires_at,
        subject=subject,
        resource=mcp_issuer_url(),
    )
    with _mcp_token_cache_lock:
        replaced = _mcp_token_cache.get(session_id)
        _mcp_token_cache[session_id] = (token, expires_at, kind)
    if replaced is not None and replaced[2].startswith(_MCP_SCORING_KIND) and replaced[0] != token:
        oauth_clients_repo().revoke_access_token(replaced[0])


def _mint_scoring_mcp_token(session_id: str, persona: dict, claims: dict, now: int) -> str:
    import uuid as _uuid
    from datetime import timedelta

    from app.auth.jwt import create_access_token
    from app.auth.scoring_identity import SCORING_CLAIM

    carried = claims[SCORING_CLAIM]
    kind = f"{_MCP_SCORING_KIND}{carried['run']}:{carried['attempt']}:{carried['initiator']}:{persona['id']}"
    cached = _cached_mcp_token(session_id, kind, persona, now)
    if cached is not None:
        return cached
    expires_at = now + _MCP_ACCESS_TOKEN_TTL_SECONDS
    token = create_access_token(
        user_id=persona["id"],
        email=persona["email"],
        expires_delta=timedelta(seconds=_MCP_ACCESS_TOKEN_TTL_SECONDS),
        token_id=_uuid.uuid4().hex,
        typ="session",
        extra_claims=claims,
    )
    _store_mcp_token(session_id, token, persona["id"], expires_at, kind)
    return token


def drop_mcp_token(session_id: str) -> None:
    from src.repositories import oauth_clients_repo

    with _mcp_token_cache_lock:
        cached = _mcp_token_cache.pop(session_id, None)
    if cached is not None:
        oauth_clients_repo().revoke_access_token(cached[0])


def _mint_mcp_access_token(session_id: str, *, native_sandbox: bool = True) -> str:
    import time as _time
    import uuid as _uuid
    from datetime import timedelta

    from app.auth.access import mint_agent_session_jwt
    from app.auth.jwt import create_access_token
    from app.auth.scoring_identity import scoring_mint_identity
    from src.repositories import users_repo

    now = int(_time.time())
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    scoring = scoring_mint_identity(session)
    if scoring is not None:
        return _mint_scoring_mcp_token(session_id, scoring[0], scoring[1], now)
    agent = None
    agent_id = getattr(session, "agent_id", None)
    if agent_id:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise HTTPException(status_code=401, detail="ticket_agent_not_found")
    user = users_repo().get_by_email(session.user_email)
    if user is None:
        raise HTTPException(status_code=401, detail="ticket_user_not_found")
    from app.auth.run_identity import NATIVE_FOUNDATION, run_shape

    shape = run_shape(agent, user["id"], NATIVE_FOUNDATION)
    agent_scoped = shape.agent_session
    kind = "agent" if agent_scoped else "owner"
    kind = f"native-{kind}"
    cached = _cached_mcp_token(session_id, kind, user, now)
    if cached is not None:
        return cached
    expires_at = now + _MCP_ACCESS_TOKEN_TTL_SECONDS
    if agent_scoped:
        token = mint_agent_session_jwt(session_id, ttl=_MCP_ACCESS_TOKEN_TTL_SECONDS)
        subject = f"agent-session:{session_id}"
    else:
        extra_claims = {"scope": "mcp-oauth", "chat_session_id": session_id}
        if shape.admin_gate_closed:
            extra_claims = {"scope": "chat", "chat_session_id": session_id, ADMIN_GATE_CLOSED_CLAIM: True}
        from src.source_access.channel_reach import channel_claims

        extra_claims.update(channel_claims(session))
        token = create_access_token(
            user_id=user["id"],
            email=user["email"],
            expires_delta=timedelta(seconds=_MCP_ACCESS_TOKEN_TTL_SECONDS),
            token_id=_uuid.uuid4().hex,
            typ="session",
            extra_claims=extra_claims,
        )
        subject = user["id"]
    _store_mcp_token(session_id, token, subject, expires_at, kind)
    return token


async def _forward_mcp_request(request: Request, token: str) -> Response:
    body = await request.body()
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _MCP_DROP_REQUEST_HEADERS}
    headers["Authorization"] = f"Bearer {token}"
    headers["Accept-Encoding"] = "identity"
    forward_request_id(headers)
    client = httpx.AsyncClient(base_url=_mcp_internal_base(), timeout=_MCP_PROXY_TIMEOUT)
    try:
        upstream_req = client.build_request("POST", _MCP_STREAMABLE_PATH, headers=headers, content=body)
        upstream = await client.send(upstream_req, stream=True)
    except BaseException:
        with contextlib.suppress(Exception):
            await client.aclose()
        raise
    passthrough_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _MCP_DROP_RESPONSE_HEADERS}

    async def _body_iter():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            try:
                with contextlib.suppress(Exception):
                    await upstream.aclose()
            finally:
                with contextlib.suppress(Exception):
                    await client.aclose()

    response = StreamingResponse(
        _body_iter(),
        status_code=upstream.status_code,
        headers=passthrough_headers,
        media_type=upstream.headers.get("content-type"),
    )
    return preserve_error_body(request.scope, response)
