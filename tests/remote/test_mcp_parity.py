from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none
from tests.remote._mcp import open_session

pytestmark = pytest.mark.remote

NON_ADMIN_PERSONAS = ("analyst_a", "analyst_b", "viewer")
PARITY_PERSONAS = ("admin", "analyst_a", "analyst_b", "viewer")
ADMIN_TOOL_PREFIX = "admin_"
ADMIN_READ_TOOLS: dict[str, dict] = {
    "admin_jobs_list": {"limit": 1},
    "admin_config_surface": {},
    "admin_source_connections_list": {},
    "admin_knowledge_digests_list": {},
}
TABLE_LABELS = ("T1_granted", "T2_ungranted", "T3_private")


@pytest.fixture(scope="module")
def mcp_sessions(persona_clients):
    return {key: open_session(client) for key, client in persona_clients.items()}


@pytest.fixture(scope="module")
def tool_names(mcp_sessions):
    return {key: session.tool_names() for key, session in mcp_sessions.items()}


def _refused(result) -> bool:
    return result.is_error or (isinstance(result.payload, dict) and result.payload.get("admin_required") is True)


@pytest.mark.parametrize("persona", NON_ADMIN_PERSONAS)
def test_tools_list_hides_admin_tools(persona, tool_names):
    leaked = sorted(n for n in tool_names[persona] if n.startswith(ADMIN_TOOL_PREFIX))
    assert tool_names[persona], f"MCP parity: tools/list for {persona} must not be empty"
    assert not leaked, (
        f"#2475: a non-admin's tools/list must hide the admin_* family; {persona} sees {len(leaked)}, e.g. {leaked[:5]}"
    )


def test_admin_tools_list_includes_admin_tools(tool_names):
    listed = [n for n in tool_names["admin"] if n.startswith(ADMIN_TOOL_PREFIX)]
    assert listed, (
        "MCP parity: the admin's tools/list must include the admin_* family (otherwise the hide check is vacuous)"
    )


@pytest.mark.parametrize("tool", sorted(ADMIN_READ_TOOLS))
def test_admin_can_call_admin_read_tool(tool, mcp_sessions, tool_names):
    if tool not in tool_names["admin"]:
        pytest.skip(f"{tool} is not offered on this instance")
    result = mcp_sessions["admin"].call(tool, ADMIN_READ_TOOLS[tool])
    assert not _refused(result), f"MCP parity: the admin must be able to call {tool}"


@pytest.mark.parametrize("tool", sorted(ADMIN_READ_TOOLS))
@pytest.mark.parametrize("persona", NON_ADMIN_PERSONAS)
def test_non_admin_cannot_call_admin_tool(persona, tool, mcp_sessions, tool_names):
    if tool not in tool_names["admin"]:
        pytest.skip(f"{tool} is not offered on this instance")
    result = mcp_sessions[persona].call(tool, ADMIN_READ_TOOLS[tool])
    assert _refused(result), f"MCP parity: {persona} calling the hidden admin tool {tool} must be refused"


@pytest.mark.parametrize("persona", PARITY_PERSONAS)
def test_whoami_matches_api_me(persona, persona_clients, mcp_sessions):
    rest = persona_clients[persona].get("/api/me")
    assert rest.status_code == 200, f"MCP parity: /api/me for {persona}; {brief(rest)}"
    result = mcp_sessions[persona].call("whoami")
    assert not result.is_error and isinstance(result.payload, dict), f"MCP parity: whoami failed for {persona}"
    rest_body = json_or_none(rest) or {}
    for key in ("email", "is_admin"):
        assert result.payload.get(key) == rest_body.get(key), (
            f"MCP parity: whoami.{key} differs from /api/me for {persona}"
        )


@pytest.mark.parametrize("persona", PARITY_PERSONAS)
def test_catalog_matches_rest(persona, persona_clients, mcp_sessions, seeded_tables):
    rest = persona_clients[persona].get("/api/v2/catalog")
    assert rest.status_code == 200, f"MCP parity: /api/v2/catalog for {persona}; {brief(rest)}"
    result = mcp_sessions[persona].call("catalog")
    assert not result.is_error and isinstance(result.payload, dict), f"MCP parity: catalog tool failed for {persona}"
    rest_ids = {str(t.get("id")) for t in (json_or_none(rest) or {}).get("tables") or [] if isinstance(t, dict)}
    mcp_ids = {str(t.get("id")) for t in result.payload.get("tables") or [] if isinstance(t, dict)}
    for label, table_id in seeded_tables.by_label().items():
        assert (table_id in rest_ids) == (table_id in mcp_ids), (
            f"MCP parity: {persona} sees {label} on REST={table_id in rest_ids} but on MCP={table_id in mcp_ids}"
        )
    if persona != "admin":
        assert rest_ids == mcp_ids, (
            f"MCP parity: {persona} catalog differs; rest_only={len(rest_ids - mcp_ids)} mcp_only={len(mcp_ids - rest_ids)}"
        )


@pytest.mark.parametrize("persona", PARITY_PERSONAS)
def test_collections_list_matches_rest(persona, persona_clients, mcp_sessions, seeded_tables, remote_config):
    rest = persona_clients[persona].get("/api/collections")
    assert rest.status_code == 200, f"MCP parity: /api/collections for {persona}; {brief(rest)}"
    result = mcp_sessions[persona].call("collections_list")
    assert not result.is_error and isinstance(result.payload, dict), (
        f"MCP parity: collections_list failed for {persona}"
    )

    def ours(items) -> set[str]:
        return {
            str(i.get("id"))
            for i in items or []
            if isinstance(i, dict) and str(i.get("name") or "").startswith(remote_config.prefix)
        }

    rest_ids = ours((json_or_none(rest) or {}).get("items"))
    mcp_ids = ours(result.payload.get("items"))
    assert rest_ids == mcp_ids, (
        f"MCP parity: {persona} sees {len(rest_ids)} run collections on REST but {len(mcp_ids)} on MCP"
    )


@pytest.mark.parametrize("table", TABLE_LABELS)
@pytest.mark.parametrize("persona", PARITY_PERSONAS)
def test_schema_matches_rest(persona, table, persona_clients, mcp_sessions, seeded_tables):
    table_id = seeded_tables.by_label()[table]
    rest = persona_clients[persona].get(f"/api/v2/schema/{table_id}")
    result = mcp_sessions[persona].call("schema", {"table_id": table_id})
    cell = f"MCP parity schema {persona} x {table}"
    if rest.status_code != 200:
        assert result.is_error, f"{cell}: REST refuses ({brief(rest)}) but MCP answers"
        return
    assert not result.is_error and isinstance(result.payload, dict), f"{cell}: REST answers 200 but MCP errors"
    rest_cols = [c.get("name") for c in (json_or_none(rest) or {}).get("columns") or [] if isinstance(c, dict)]
    mcp_cols = [c.get("name") for c in result.payload.get("columns") or [] if isinstance(c, dict)]
    assert rest_cols == mcp_cols, f"{cell}: column lists differ ({len(rest_cols)} vs {len(mcp_cols)})"


@pytest.mark.parametrize("table", TABLE_LABELS)
@pytest.mark.parametrize("persona", PARITY_PERSONAS)
def test_query_matches_rest(persona, table, persona_clients, mcp_sessions, seeded_tables):
    table_id = seeded_tables.by_label()[table]
    sql = f"SELECT count(*) FROM {table_id}"
    rest = persona_clients[persona].post("/api/query", json={"sql": sql})
    result = mcp_sessions[persona].call("query", {"sql": sql})
    cell = f"MCP parity query {persona} x {table}"
    if rest.status_code != 200:
        assert result.is_error, f"{cell}: REST refuses ({brief(rest)}) but MCP answers"
        return
    assert not result.is_error and isinstance(result.payload, dict), f"{cell}: REST answers 200 but MCP errors"
    assert result.payload.get("rows") == (json_or_none(rest) or {}).get("rows"), f"{cell}: rows differ"
