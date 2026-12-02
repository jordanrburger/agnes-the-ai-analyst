from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.product_events import client_names, emit
from src.product_events.schema import normalise_client

MCP_MOUNT = "/api/mcp/http"


class _RecordingRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def append(self, row, *, conn=None, upsert=False):
        self.rows.append(row)
        return row["event_id"]


@pytest.fixture
def store(monkeypatch):
    entries: dict[str, dict] = {}

    def remember(*, credential_key, client_name, client_version, user_agent):
        entries[credential_key] = {
            "client_name": normalise_client(client_name, user_agent),
            "client_version": client_version,
            "user_agent": user_agent,
        }

    monkeypatch.setattr(client_names, "remember", remember)
    monkeypatch.setattr(client_names, "lookup", entries.get)
    monkeypatch.setattr(client_names, "available", lambda: True)
    return entries


@pytest.fixture
def events(monkeypatch):
    repo = _RecordingRepo()
    monkeypatch.setattr(emit, "_repo", lambda: repo)
    monkeypatch.setattr(emit, "enabled", lambda: True)
    return repo


@pytest.fixture
def pat_token(seeded_app_fresh):
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id="analyst1", email="analyst@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="client-name-test",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    return token


@pytest.fixture
def mcp_client(seeded_app_fresh):
    with seeded_app_fresh["client"] as client:
        server = client.app.state.mcp_streamable_instance

        @server.tool()
        async def probe_ok() -> dict:
            return {"fine": True}

        @server.tool()
        async def probe_error() -> dict:
            return {"error": "boom"}

        yield client


@pytest.fixture
def chat_session_id(seeded_app_fresh):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB).id


@pytest.fixture
def chat_token(seeded_app_fresh, chat_session_id):
    from app.auth.jwt import create_access_token
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID
    from app.auth.public_url import mcp_issuer_url
    from src.repositories import oauth_clients_repo

    token = create_access_token(
        user_id="analyst1",
        email="analyst@test.com",
        expires_delta=timedelta(hours=1),
        token_id=uuid.uuid4().hex,
        typ="session",
        extra_claims={"scope": "mcp-oauth", "chat_session_id": chat_session_id},
    )
    oauth_clients_repo().save_access_token(
        token=token,
        client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID,
        scopes=["read"],
        expires_at=int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        subject="analyst1",
        resource=mcp_issuer_url(),
    )
    return token


def _rpc(client, token, method, params):
    return client.post(
        MCP_MOUNT,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        follow_redirects=True,
    )


def test_initialize_stores_client_name_and_tool_call_carries_it(mcp_client, pat_token, store, events):
    initialize = {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "claude-code", "version": "2.1.0"},
    }
    r = _rpc(mcp_client, pat_token, "initialize", initialize)
    assert r.status_code == 200, r.text
    key = f"pat:{hashlib.sha256(pat_token.encode()).hexdigest()}"
    assert store[key]["client_name"] == "claude_code"
    assert store[key]["client_version"] == "2.1.0"

    refused = _rpc(mcp_client, "not-a-token", "initialize", initialize)
    assert refused.status_code == 401
    assert list(store) == [key]

    r = _rpc(mcp_client, pat_token, "tools/call", {"name": "probe_ok", "arguments": {}})
    assert r.status_code == 200, r.text
    (row,) = [e for e in events.rows if e["event"] == "tool.called"]
    assert row["client_name"] == "claude_code"
    assert row["client_kind"] == "mcp"
    assert row["tool_name"] == "probe_ok"
    assert row["ok"] is True
    assert row["attrs"]["user_agent"] and row["attrs"]["args_hash"]

    from src.repositories import audit_repo

    audited, _ = audit_repo().query(action="mcp.tool_call", user_id="analyst1", limit=5)
    params = audited[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params["client"] == "claude_code"


def test_client_without_initialize_is_named_from_request_meta(mcp_client, pat_token, seeded_app_fresh, store, events):
    meta = {"_meta": {"io.modelcontextprotocol/clientInfo": {"name": "claude-code", "version": "2.1.326"}}}
    assert _rpc(mcp_client, pat_token, "tools/list", meta).status_code == 200
    r = _rpc(mcp_client, pat_token, "tools/call", {"name": "probe_ok", "arguments": {}, **meta})
    assert r.status_code == 200, r.text
    key = f"pat:{hashlib.sha256(pat_token.encode()).hexdigest()}"
    assert store[key]["client_name"] == "claude_code"
    assert store[key]["client_version"] == "2.1.326"
    (row,) = [e for e in events.rows if e["event"] == "tool.called"]
    assert row["client_name"] == "claude_code"

    summary = mcp_client.get(
        "/api/admin/telemetry/summary",
        headers={"Authorization": f"Bearer {seeded_app_fresh['admin_token']}"},
    )
    assert summary.status_code == 200, summary.text
    assert {"client": "claude_code", "tool_calls": 1, "users": 1, "failed": 0} in summary.json()["mcp_clients"]


def test_tool_error_payload_is_not_ok(mcp_client, pat_token, events):
    r = _rpc(mcp_client, pat_token, "tools/call", {"name": "probe_error", "arguments": {}})
    assert r.status_code == 200, r.text
    (row,) = [e for e in events.rows if e["tool_name"] == "probe_error"]
    assert row["ok"] is False
    assert row["error_type"] == "tool_error"


def test_register_with_an_initialize_body_stores_nothing(mcp_client, store):
    r = mcp_client.post(
        f"{MCP_MOUNT}/register",
        json={
            "client_name": "not-a-client",
            "redirect_uris": ["http://localhost:1/cb"],
            "method": "initialize",
            "params": {"clientInfo": {"name": "claude-code", "version": "9.9"}},
        },
        headers={"Authorization": "Bearer not-a-real-token", "User-Agent": "attacker/1.0"},
    )
    assert r.status_code in (200, 201, 400, 401, 404, 422)
    assert store == {}


def test_tool_call_from_chat_carries_the_executing_turn(mcp_client, chat_token, chat_session_id, pat_token, events):
    from app.chat.session_status import publish_executing_turn

    call = {"name": "probe_ok", "arguments": {}}
    publish_executing_turn(chat_session_id, "turn-77")
    try:
        assert _rpc(mcp_client, chat_token, "tools/call", call).status_code == 200
        assert _rpc(mcp_client, pat_token, "tools/call", call).status_code == 200
    finally:
        publish_executing_turn(chat_session_id, None)
    assert _rpc(mcp_client, chat_token, "tools/call", call).status_code == 200
    assert [e["attrs"]["turn_id"] for e in events.rows if e["event"] == "tool.called"] == ["turn-77", None, None]
