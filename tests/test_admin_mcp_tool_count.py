"""``GET /api/admin/mcp-sources`` / ``.../{id}`` — the TOOLS count (#2828).

The list page's TOOLS column always showed 0: ``list_mcp_sources`` never
computed a per-source count at all, so the field the frontend already knew
how to render (``typeof s.tool_count === "number"``) was simply absent from
every row. This is the regression test for the fix — both the bulk list
endpoint and the detail endpoint must report the number of ENABLED tools,
never counting a disabled one.
"""

from __future__ import annotations

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository


def _seed_source_with_tools(source_id: str, *, enabled: int, disabled: int = 0) -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name=f"tc-{source_id}",
        transport="http",
        url=f"https://upstream.example.com/{source_id}",
    )
    tools = ToolRegistryRepository(conn)
    for i in range(enabled):
        tools.upsert(
            tool_id=f"{source_id}.e{i}",
            source_id=source_id,
            original_name=f"tool_e{i}",
            exposed_name=f"tool_e{i}",
            mode=PASSTHROUGH,
            enabled=True,
        )
    for i in range(disabled):
        tools.upsert(
            tool_id=f"{source_id}.d{i}",
            source_id=source_id,
            original_name=f"tool_d{i}",
            exposed_name=f"tool_d{i}",
            mode=PASSTHROUGH,
            enabled=False,
        )
    conn.close()


def _hdr(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def test_list_endpoint_reports_real_tool_counts(seeded_app):
    _seed_source_with_tools("tc_src_a", enabled=3, disabled=1)
    _seed_source_with_tools("tc_src_b", enabled=0)
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    by_id = {row["id"]: row for row in r.json()}

    assert by_id["tc_src_a"]["tool_count"] == 3, "disabled tools must not inflate the count"
    assert by_id["tc_src_b"]["tool_count"] == 0


def test_detail_endpoint_reports_the_same_count_as_the_list(seeded_app):
    _seed_source_with_tools("tc_src_c", enabled=2, disabled=2)
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources/tc_src_c", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tool_count"] == 2
    assert len(body["tools"]) == 4, "the detail view's own tools list is unaffected — it still lists all of them"
