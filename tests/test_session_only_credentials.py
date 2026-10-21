"""AGN-002 P0: agent-surface credentials must never reach a session-only route.

`require_session_token` guards every route that mints a durable credential
(`POST /auth/tokens`, `POST /api/mcp-connect/token`, agent PATs, the Cowork
bundle, setup codes). The chat sandbox's broker replays requests in-process
under a JWT it mints itself, and that JWT read as an interactive session, so a
sandbox could mint its user a 365-day PAT. The same held for the MCP-OAuth
connector token.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.auth.jwt import create_access_token
from app.chat.types import Surface
from src.db import get_system_db
from src.repositories import access_token_repo, audit_repo, chat_session_repo, ticket_repo
from src.repositories.users import UserRepository

_USER_ID = "agn002_user"
_EMAIL = "agn002@test.com"


@pytest.fixture
def seeded_session(e2e_env):
    conn = get_system_db()
    UserRepository(conn).create(id=_USER_ID, email=_EMAIL, name="AGN-002 User")
    conn.close()
    session = chat_session_repo().create_session(user_email=_EMAIL, surface=Surface.WEB)
    return session.id


def _broker_replay(app, tok: str, method: str, path: str, body=None) -> httpx.Response:
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(
                "/api/broker/agnes-api",
                headers={"Authorization": f"Bearer {tok}"},
                json={"method": method, "path": path, "body": body},
            )

    return asyncio.run(_run())


def _user_pats() -> list[dict]:
    return access_token_repo().list_for_user(_USER_ID, include_revoked=True)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/mcp-connect/token", None),
        ("/auth/tokens", {"name": "from-sandbox", "expires_in_days": 30}),
    ],
)
def test_broker_replay_cannot_mint_a_pat(shared_app, seeded_session, path, body):
    tok = ticket_repo().mint(seeded_session, "main")

    r = _broker_replay(shared_app, tok, "POST", path, body)

    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "interactive_session_required"
    assert _user_pats() == []


def test_broker_refusal_is_audited(shared_app, seeded_session):
    tok = ticket_repo().mint(seeded_session, "main")

    _broker_replay(shared_app, tok, "POST", "/api/mcp-connect/token")

    rows, _ = audit_repo().query(action="broker_session_route_rejected")
    params = [row["params"] if isinstance(row["params"], dict) else json.loads(row["params"]) for row in rows]
    assert [p["path"] for p in params] == ["/api/mcp-connect/token"]


def test_broker_still_replays_ordinary_routes(shared_app, seeded_session):
    tok = ticket_repo().mint(seeded_session, "main")

    r = _broker_replay(shared_app, tok, "GET", "/auth/tokens")

    assert r.status_code == 200, r.text


def _solo_chat_jwt(session_id: str) -> str:
    return create_access_token(
        user_id=_USER_ID, email=_EMAIL, extra_claims={"scope": "chat", "chat_session_id": session_id}
    )


def _runner_jwt(session_id: str) -> str:
    from app.auth.access import mint_session_jwt

    return mint_session_jwt(_EMAIL, session_id)


def _mcp_oauth_jwt(session_id: str) -> str:
    from tests.helpers.auth import mint_mcp_oauth_token

    return mint_mcp_oauth_token(_USER_ID, _EMAIL)


@pytest.mark.parametrize(
    ("mint", "kind"),
    [
        (_solo_chat_jwt, "a chat-session credential"),
        (_runner_jwt, "a chat-session credential"),
        (_mcp_oauth_jwt, "an MCP connector token"),
    ],
    ids=["broker-solo-replay", "chat-runner", "mcp-oauth"],
)
@pytest.mark.parametrize("path", ["/auth/tokens", "/api/mcp-connect/token"])
def test_agent_surface_credential_cannot_mint_a_pat_directly(shared_app, seeded_session, mint, kind, path):
    client = TestClient(shared_app)

    r = client.post(
        path,
        headers={"Authorization": f"Bearer {mint(seeded_session)}"},
        json={"name": "direct", "expires_in_days": 30},
    )

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "interactive_session_required"
    assert detail["message"].startswith(f"This endpoint requires an interactive session, not {kind}.")
    assert "web UI" in detail["message"]
    assert _user_pats() == []


def test_browser_session_still_mints_a_pat(shared_app, seeded_session):
    client = TestClient(shared_app)
    browser_jwt = create_access_token(user_id=_USER_ID, email=_EMAIL)

    r = client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {browser_jwt}"},
        json={"name": "interactive", "expires_in_days": 30},
    )

    assert r.status_code == 201, r.text
    assert [p["name"] for p in _user_pats()] == ["interactive"]


def _request_with_bearer(token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/auth/tokens",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
        }
    )


@pytest.mark.parametrize("typ", ["co_session", "agent_session"])
def test_multi_party_chat_tokens_classify_as_chat_credentials(e2e_env, typ):
    from app.auth.dependencies import non_interactive_credential_kind

    token = create_access_token(
        user_id=f"{typ}:chat_x", email="", typ=typ, extra_claims={"scope": "chat", "chat_session_id": "chat_x"}
    )
    unscoped = create_access_token(user_id=f"{typ}:chat_x", email="", typ=typ)

    assert non_interactive_credential_kind(_request_with_bearer(token)) == "a chat-session credential"
    assert non_interactive_credential_kind(_request_with_bearer(unscoped)) == "a chat-session credential"


def test_restricted_principal_gets_a_403_not_a_crash(e2e_env):
    from app.auth.dependencies import require_session_token
    from app.auth.session_principal import SessionPrincipal

    principal = SessionPrincipal(
        session_id="chat_x", participant_user_ids=["u1"], participant_emails=["u1@test.com"], intersection={}
    )
    browser_jwt = create_access_token(user_id="u1", email="u1@test.com")

    with pytest.raises(HTTPException) as exc:
        require_session_token(_request_with_bearer(browser_jwt), user=principal)

    assert exc.value.status_code == 403


def test_broker_gate_detects_session_only_routes_by_dependency(shared_app):
    from app.api.broker import _route_requires_session_token

    assert _route_requires_session_token(shared_app, "POST", "/auth/tokens")
    assert _route_requires_session_token(shared_app, "POST", "/api/mcp-connect/token")
    assert not _route_requires_session_token(shared_app, "GET", "/auth/tokens")
    assert not _route_requires_session_token(shared_app, "GET", "/api/me/home-stats")
