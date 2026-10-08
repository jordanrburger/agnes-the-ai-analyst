from __future__ import annotations

import asyncio

import pytest

from src.mcp_tool_shape import input_schema_problem

GOOD = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}

BAD = [
    ([], "JSON object"),
    ({"required": 5}, "required"),
    ({"required": [1]}, "required"),
    ({"properties": {"q": {}}, "required": ["missing"]}, "missing"),
    ({"properties": [1, 2]}, "properties"),
    ({"properties": {"q": "string"}}, "q"),
    ({"properties": {"__forward": {"type": "string"}}}, "__forward"),
]


@pytest.mark.parametrize(
    "schema",
    [GOOD, {}, {"type": "object", "properties": {}}, {"properties": {"repo-name": {}}}, {"properties": {"any": True}}],
)
def test_accepts_well_formed_schemas(schema):
    assert input_schema_problem(schema) is None


@pytest.mark.parametrize(("schema", "named"), BAD)
def test_refuses_malformed_schemas_naming_the_problem(schema, named):
    problem = input_schema_problem(schema)
    assert problem is not None
    assert named in problem


def _auth(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _source(seeded_app):
    pytest.importorskip("mcp", reason="mcp SDK not installed")
    created = seeded_app["client"].post(
        "/api/admin/mcp-sources",
        headers=_auth(seeded_app),
        json={"name": "shape_src", "transport": "http", "url": "https://up.example.com/mcp"},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _tool(source_id, schema):
    return {
        "tool_id": f"{source_id}.shape_tool",
        "source_id": source_id,
        "original_name": "shape_tool",
        "exposed_name": "shape_tool",
        "mode": "passthrough",
        "input_schema": schema,
    }


@pytest.mark.parametrize(("schema", "named"), BAD[1:])
def test_admin_api_refuses_to_store_a_malformed_schema(seeded_app, schema, named):
    source_id = _source(seeded_app)
    r = seeded_app["client"].post("/api/admin/mcp-tools", headers=_auth(seeded_app), json=_tool(source_id, schema))
    assert r.status_code == 422
    assert named in r.text


def test_admin_api_refuses_a_malformed_schema_on_update(seeded_app):
    source_id = _source(seeded_app)
    client = seeded_app["client"]
    created = client.post("/api/admin/mcp-tools", headers=_auth(seeded_app), json=_tool(source_id, GOOD))
    assert created.status_code == 201, created.text
    tool_id = f"{source_id}.shape_tool"
    r = client.put(f"/api/admin/mcp-tools/{tool_id}", headers=_auth(seeded_app), json={"input_schema": {"required": 5}})
    assert r.status_code == 422
    stored = client.get(f"/api/admin/mcp-tools/{tool_id}", headers=_auth(seeded_app))
    assert stored.json()["input_schema"] == GOOD


class _Sources:
    def get(self, source_id):
        return {"id": source_id, "name": "up", "enabled": True}


class _Tools:
    def __init__(self, rows):
        self.rows = rows

    def list_by_mode(self, mode, enabled_only=True):
        return list(self.rows)


def _row(name, schema):
    return {
        "tool_id": f"t-{name}",
        "source_id": "src-up",
        "original_name": name,
        "exposed_name": name,
        "input_schema": schema,
        "description": "d",
        "mutating": False,
    }


def test_one_stored_bad_schema_does_not_stop_the_other_tools(monkeypatch):
    pytest.importorskip("mcp", reason="mcp SDK not installed")
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp import tools_generator as tg

    rows = [_row("first_ok", GOOD), _row("broken", {"required": 5}), _row("last_ok", GOOD)]
    monkeypatch.setattr(tg, "mcp_sources_repo", lambda: _Sources())
    monkeypatch.setattr(tg, "tool_registry_repo", lambda: _Tools(rows))
    monkeypatch.setattr("src.wallet.access_classify.without_purchased", lambda rows, key: rows)

    registered = tg.register_passthrough_tools(MCPServer("t"), caller_id_fn=lambda: None)

    assert registered == ["first_ok", "last_ok"]


def test_a_dunder_argument_does_not_shadow_the_forwarding_helper(monkeypatch):
    from app.api.mcp import tools_generator as tg

    seen = {}

    async def fake_forward(**kwargs):
        seen.update(kwargs)
        return "ok"

    monkeypatch.setattr(tg, "_forward_with_gates", fake_forward)
    fn = tg._make_passthrough_callable(
        {"id": "s", "name": "up"},
        "tool",
        {"type": "object", "properties": {"__forward": {"type": "string"}, "q": {"type": "string"}}},
    )

    assert asyncio.run(fn(__forward="x", q="y")) == "ok"
    assert seen["arguments"] == {"__forward": "x", "q": "y"}
