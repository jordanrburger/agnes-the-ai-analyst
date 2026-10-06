from __future__ import annotations

import asyncio
import sys

import pytest
from cryptography.fernet import Fernet

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client
from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository

_FAKE_UPSTREAM = """
import os
from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-upstream")


@server.tool()
def echo_token() -> str:
    return os.environ.get("FAKE_UPSTREAM_TOKEN", "")


server.run()
"""


def test_duckdb_backend_ordinary_mcp_unaffected(seeded_app, tmp_path, monkeypatch):
    from src.mcp_source_grants import seed_default_mcp_source_grants
    from src.repositories import resource_grants_repo, shared_secrets_repo, use_pg, user_groups_repo
    from src.wallet.access_classify import is_purchased_source, purchased_source_ids

    assert use_pg() is False
    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "0")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    script = tmp_path / "fake_upstream.py"
    script.write_text(_FAKE_UPSTREAM)

    conn = get_system_db()
    try:
        MCPSourceRepository(conn).upsert(
            id="src_duck",
            name="duck-upstream",
            transport="stdio",
            command=sys.executable,
            args=[str(script)],
            auth_secret_env="FAKE_UPSTREAM_TOKEN",
        )
        source = MCPSourceRepository(conn).get("src_duck")
    finally:
        conn.close()
    shared_secrets_repo().upsert("src_duck", "duck-shared-secret")

    assert purchased_source_ids() == frozenset()
    assert is_purchased_source("src_duck") is False

    response = seeded_app["client"].get(
        "/api/admin/mcp-sources", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert response.status_code == 200, response.text
    assert "src_duck" in {s["id"] for s in response.json()}

    seed_default_mcp_source_grants()
    everyone = user_groups_repo().get_by_name("Everyone")
    grants = resource_grants_repo().list_all(resource_type="mcp_source")
    assert any(g["resource_id"] == "src_duck" and g["group_id"] == everyone["id"] for g in grants)

    assert mcp_client.resolve_source_credential(source) == ("duck-shared-secret", "shared")
    tools = asyncio.run(mcp_client.list_tools_async(source))
    assert [t.name for t in tools] == ["echo_token"]
    result = asyncio.run(mcp_client.call_tool_async(source, "echo_token", {}))
    assert result.text == "duck-shared-secret"
