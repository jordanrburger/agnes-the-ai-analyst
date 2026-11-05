from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID
from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
from src.repositories import chat_session_repo

_MCP_STREAMABLE_PATH = "/api/mcp/http/"


def _mcp_internal_base() -> str:
    return os.environ.get("AGNES_MCP_INTERNAL_URL", "http://localhost:8000").rstrip("/")


_MCP_PROXY_TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0)
_MCP_ACCESS_TOKEN_TTL_SECONDS = 15 * 60
_MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS = 60
_MCP_SCOPES = ["read"]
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


def _mint_mcp_access_token(session_id: str, *, native_sandbox: bool = True) -> str:
    import time as _time
    import uuid as _uuid
    from datetime import timedelta

    from app.auth.access import mint_agent_session_jwt
    from app.auth.jwt import create_access_token
    from app.auth.public_url import mcp_issuer_url
    from src.repositories import oauth_clients_repo, users_repo

    now = int(_time.time())
    session = chat_session_repo().get_session(session_id)
    if session is None:
        raise HTTPException(status_code=401, detail="ticket_session_not_found")
    if getattr(session, "is_co_session", False):
        raise HTTPException(status_code=403, detail="mcp_not_available_to_co_session")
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
    with _mcp_token_cache_lock:
        cached = _mcp_token_cache.get(session_id)
        if cached and cached[2] == kind and (cached[1] - _MCP_ACCESS_TOKEN_REFRESH_MARGIN_SECONDS > now):
            return cached[0]
        _prune_mcp_token_cache(now)
    expires_at = now + _MCP_ACCESS_TOKEN_TTL_SECONDS
    if agent_scoped:
        token = mint_agent_session_jwt(session_id, ttl=_MCP_ACCESS_TOKEN_TTL_SECONDS)
        subject = f"agent-session:{session_id}"
    else:
        extra_claims = {"scope": "mcp-oauth", "chat_session_id": session_id}
        if shape.admin_gate_closed:
            extra_claims = {"scope": "chat", "chat_session_id": session_id, ADMIN_GATE_CLOSED_CLAIM: True}
        token = create_access_token(
            user_id=user["id"],
            email=user["email"],
            expires_delta=timedelta(seconds=_MCP_ACCESS_TOKEN_TTL_SECONDS),
            token_id=_uuid.uuid4().hex,
            typ="session",
            extra_claims=extra_claims,
        )
        subject = user["id"]
    oauth_clients_repo().save_access_token(
        token=token,
        client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID,
        scopes=list(_MCP_SCOPES),
        expires_at=expires_at,
        subject=subject,
        resource=mcp_issuer_url(),
    )
    with _mcp_token_cache_lock:
        _mcp_token_cache[session_id] = (token, expires_at, kind)
    return token


async def _forward_mcp_request(
    request: Request,
    token: str,
    *,
    authorize_body: Callable[[], Awaitable[Any]] | None = None,
    body: bytes | None = None,
) -> Response:
    body = await request.body() if body is None else body
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _MCP_DROP_REQUEST_HEADERS}
    headers["Authorization"] = f"Bearer {token}"
    headers["Accept-Encoding"] = "identity"
    if authorize_body is None:
        client = httpx.AsyncClient(base_url=_mcp_internal_base(), timeout=_MCP_PROXY_TIMEOUT)
    else:
        client = httpx.AsyncClient(
            base_url=_mcp_internal_base(), timeout=_MCP_PROXY_TIMEOUT, trust_env=False, follow_redirects=False
        )
    guarded_body = None
    if authorize_body is not None:
        from app.chat.copilot_routing import RoutedRequestBody

        guarded_body = RoutedRequestBody(body, authorize_body)
        headers["Content-Length"] = str(len(body))
    try:
        upstream_req = client.build_request(
            "POST", _MCP_STREAMABLE_PATH, headers=headers, content=guarded_body if guarded_body is not None else body
        )
        if guarded_body is None:
            upstream = await client.send(upstream_req, stream=True)
        else:
            upstream_req.extensions["trace"] = guarded_body.trace
            upstream_req.extensions["timeout"]["write"] = 5.0
            try:
                async with asyncio.timeout(None) as deadline:
                    guarded_body.deadline = deadline
                    upstream = await client.send(upstream_req, stream=True)
            except TimeoutError as exc:
                raise HTTPException(status_code=503, detail="copilot_gateway_mcp_dispatch_unavailable") from exc
            finally:
                await guarded_body.aclose()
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

    return StreamingResponse(
        _body_iter(),
        status_code=upstream.status_code,
        headers=passthrough_headers,
        media_type=upstream.headers.get("content-type"),
    )
