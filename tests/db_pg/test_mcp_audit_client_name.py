from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.product_events import emit

pytestmark = pytest.mark.pg_only

MCP_MOUNT = "/api/mcp/http"


def _rpc(client, token, method, params):
    return client.post(
        MCP_MOUNT,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        follow_redirects=True,
    )


def test_tool_call_audit_carries_the_client_name_with_product_events_off(state_backend, seeded_app_both_fresh):
    if state_backend != "pg":
        pytest.skip("client names are stored on Postgres only")
    assert emit.enabled() is False

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo, audit_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id="analyst1", email="analyst@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="client-name-audit",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    client = seeded_app_both_fresh["client"]
    with client:
        server = client.app.state.mcp_streamable_instance

        @server.tool()
        async def probe_ok() -> dict:
            return {"fine": True}

        init = {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "claude-code", "version": "2.1.0"},
        }
        assert _rpc(client, token, "initialize", init).status_code == 200
        assert _rpc(client, token, "tools/call", {"name": "probe_ok", "arguments": {}}).status_code == 200

    rows, _ = audit_repo().query(action="mcp.tool_call", user_id="analyst1", limit=5)
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params["client"] == "claude_code"

    from src.product_events import client_names

    stored = client_names.lookup(client_names.credential_key_for_token(token))
    assert stored["user_agent"] is None
