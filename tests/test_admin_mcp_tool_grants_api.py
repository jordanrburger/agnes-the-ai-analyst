
from __future__ import annotations

from src.db import get_system_db
from src.repositories import user_groups_repo
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository


def _hdr(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _seed_tool(source_id: str, tool_id: str) -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name=f"grants-test-{source_id}",
        transport="http",
        url=f"https://upstream.example.com/{source_id}",
    )
    ToolRegistryRepository(conn).upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="do_thing",
        exposed_name="do_thing",
        mode=PASSTHROUGH,
        enabled=True,
    )
    conn.close()


def test_grants_endpoint_reflects_true_state(seeded_app):
    client = seeded_app["client"]
    tool_id = "grants-api-tool-1.do_thing"
    _seed_tool("grants-api-src-1", tool_id)
    everyone = user_groups_repo().get_by_name("Everyone")

    r = client.get(f"/api/admin/mcp-tools/{tool_id}/grants", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    assert r.json()["grants"] == []

    r = client.post(
        f"/api/admin/mcp-tools/{tool_id}/grants",
        json={"group_id": everyone["id"]},
        headers=_hdr(seeded_app),
    )
    assert r.status_code == 200, r.text

    r = client.get(f"/api/admin/mcp-tools/{tool_id}/grants", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    grants = r.json()["grants"]
    assert grants == [{"group_id": everyone["id"], "allow_mutating": False}]

    r = client.delete(
        f"/api/admin/mcp-tools/{tool_id}/grants/{everyone['id']}",
        headers=_hdr(seeded_app),
    )
    assert r.status_code == 204, r.text

    r = client.get(f"/api/admin/mcp-tools/{tool_id}/grants", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    assert r.json()["grants"] == []


def test_grants_endpoint_404s_for_an_unknown_tool(seeded_app):
    client = seeded_app["client"]
    r = client.get("/api/admin/mcp-tools/does-not-exist/grants", headers=_hdr(seeded_app))
    assert r.status_code == 404, r.text
