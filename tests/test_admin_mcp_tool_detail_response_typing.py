"""``GET /api/admin/mcp-tools/{tool_id}`` is typed with ``response_model``.

Pins the exact JSON shape — including ``grants``/``grant_rows`` — so a future
change to ``_serialize_tool`` or ``MCPToolDetail`` cannot silently drop or
rename a field the grants admin page reads.
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository


def _auth(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _seed_group(conn, *, name: str) -> str:
    g = UserGroupsRepository(conn).create(name=name, description="", created_by="test")
    gid = g["id"] if isinstance(g, dict) else g
    UserGroupMembersRepository(conn).add_member("analyst1", gid, source="test")
    return gid


def test_get_mcp_tool_response_shape(seeded_app):
    conn = get_system_db()
    gid = _seed_group(conn, name="tool_detail_typing")
    MCPSourceRepository(conn).upsert(
        id="src_detail_typing", name="src_detail_typing", transport="stdio", command="true"
    )
    ToolRegistryRepository(conn).upsert(
        tool_id="tool_detail_typing",
        source_id="src_detail_typing",
        original_name="do_thing",
        exposed_name="do_thing",
        mode="passthrough",
        description="does the thing",
        mutating=True,
    )
    ToolRegistryRepository(conn).add_grant("tool_detail_typing", gid, allow_mutating=True)
    conn.close()

    r = seeded_app["client"].get("/api/admin/mcp-tools/tool_detail_typing", headers=_auth(seeded_app))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["tool_id"] == "tool_detail_typing"
    assert body["source_id"] == "src_detail_typing"
    assert body["original_name"] == "do_thing"
    assert body["exposed_name"] == "do_thing"
    assert body["mode"] == "passthrough"
    assert body["description"] == "does the thing"
    assert body["mutating"] is True
    assert body["admin_read_only"] is False
    assert body["enabled"] is True
    assert body["pii_fields"] == []
    assert body["grants"] == [gid]
    assert body["grant_rows"] == [{"group_id": gid, "allow_mutating": True}]
    assert set(body.keys()) == {
        "tool_id",
        "source_id",
        "original_name",
        "exposed_name",
        "mode",
        "table_id",
        "input_schema",
        "description",
        "mutating",
        "admin_read_only",
        "pii_fields",
        "rate_limit_pm",
        "schedule",
        "projection_map",
        "enabled",
        "created_at",
        "updated_at",
        "grants",
        "grant_rows",
    }


def test_get_mcp_tool_still_404s_for_an_unknown_id(seeded_app):
    r = seeded_app["client"].get("/api/admin/mcp-tools/does-not-exist", headers=_auth(seeded_app))
    assert r.status_code == 404
    assert r.json()["detail"] == "mcp_tool_not_found"
