"""``GET /api/admin/mcp-sources`` reports each source's registered tool count.

The legacy Jinja page (``admin_mcp_sources.html``) reads ``s.tool_count`` to
render the Tools column, but ``_serialize_source`` never set that key, so the
column always showed 0 regardless of how many tools were actually registered
against the source. This pins the list endpoint to compute it — one query
across every tool (``list_all``), grouped in Python, not one query per source.
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import ToolRegistryRepository


def _auth(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _seed_source(source_id: str, **over) -> None:
    row = {
        "id": source_id,
        "name": source_id,
        "transport": "stdio",
        "command": "true",
    }
    row.update(over)
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(**row)
    conn.close()


def _seed_tool(tool_id: str, source_id: str, **over) -> None:
    row = {
        "tool_id": tool_id,
        "source_id": source_id,
        "original_name": tool_id,
        "exposed_name": tool_id,
        "mode": "passthrough",
    }
    row.update(over)
    conn = get_system_db()
    ToolRegistryRepository(conn).upsert(**row)
    conn.close()


def test_list_reports_the_registered_tool_count(seeded_app):
    _seed_source("src_with_tools")
    _seed_source("src_no_tools")
    _seed_tool("tool_a", "src_with_tools")
    _seed_tool("tool_b", "src_with_tools")

    r = seeded_app["client"].get("/api/admin/mcp-sources", headers=_auth(seeded_app))
    assert r.status_code == 200, r.text
    by_id = {row["id"]: row for row in r.json()}

    assert by_id["src_with_tools"]["tool_count"] == 2
    assert by_id["src_no_tools"]["tool_count"] == 0


def test_detail_reports_the_registered_tool_count_too(seeded_app):
    _seed_source("src_detail_tools")
    _seed_tool("tool_c", "src_detail_tools")

    r = seeded_app["client"].get("/api/admin/mcp-sources/src_detail_tools", headers=_auth(seeded_app))
    assert r.status_code == 200, r.text
    assert r.json()["tool_count"] == 1
