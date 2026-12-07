from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_api_pg import _auth


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture(autouse=True)
def _switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name, *a, **k: True if name == "agent_workflows" else real(name, *a, **k)
    )


def _tool(registry, tool_id, source, name, **fields):
    registry.upsert(
        tool_id=tool_id,
        source_id=source,
        original_name=name,
        exposed_name=f"{source}__{name}",
        mode=fields.pop("mode", "passthrough"),
        input_schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
        description=f"{name} text",
        schedule=fields.pop("schedule", None),
        **fields,
    )


def _seed(admin_group_gated: bool = False):
    from app.auth.access import everyone_tool_group_id
    from app.resource_types import ResourceType
    from src.repositories import mcp_sources_repo, resource_grants_repo, tool_registry_repo

    mcp_sources_repo().upsert(id="src-crm", name="CRM", transport="http", url="https://crm.example.com/mcp")
    registry = tool_registry_repo()
    _tool(registry, "t-list", "src-crm", "list_accounts", mutating=False, admin_read_only=True)
    _tool(registry, "t-make", "src-crm", "create_ticket", mutating=True)
    _tool(registry, "t-off", "src-crm", "retired", enabled=False)
    _tool(registry, "t-secret", "src-crm", "export_everything", mutating=False, admin_read_only=True)
    _tool(registry, "t-mat", "src-crm", "snapshot", mode="materialize", schedule="every 1h")
    everyone = everyone_tool_group_id()
    registry.add_grant("t-list", everyone, False)
    registry.add_grant("t-make", everyone, True)
    if admin_group_gated:
        from src.db_pg import get_engine

        with get_engine().connect() as conn:
            admin_group = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Admin'")).scalar()
        resource_grants_repo().create(
            group_id=admin_group, resource_type=ResourceType.MCP_SOURCE.value, resource_id="src-crm", source="test"
        )


@pytest.mark.pg_only
def test_a_visible_connection_lists_its_enabled_passthrough_tools_with_the_callers_rights(
    state_backend, seeded_app_both
):
    _seed()
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for value in ("src-crm", "crm"):
        r = c.get("/api/workflows/connection-tools", params={"connection": value}, headers=tok)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["source"]["id"] == "src-crm" and body["source"]["connected"] is True
        assert [(t["name"], t["read_only"], t["mutating"], t["may_call"], t["description"]) for t in body["tools"]] == [
            ("create_ticket", False, True, True, "create_ticket text"),
            ("list_accounts", True, False, True, "list_accounts text"),
        ]
        assert body["tools"][0]["input_schema"]["properties"]["limit"] == {"type": "integer"}


@pytest.mark.pg_only
def test_a_connection_the_caller_cannot_see_or_that_does_not_exist_is_not_found(state_backend, seeded_app_both):
    _seed(admin_group_gated=True)
    c = seeded_app_both["client"]
    hidden = c.get(
        "/api/workflows/connection-tools",
        params={"connection": "src-crm"},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    missing = c.get(
        "/api/workflows/connection-tools",
        params={"connection": "nothing"},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    for r in (hidden, missing):
        assert (r.status_code, r.json()["detail"]["error"]) == (404, "connection_not_found")
    probed = c.get(
        "/api/workflows/connection-tools",
        params={"connection": "src-crm", "probe": "true"},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    assert (probed.status_code, probed.json()) == (200, {"source": None, "tools": []})
    seen = c.get(
        "/api/workflows/connection-tools",
        params={"connection": "src-crm"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert seen.status_code == 200
    assert "export_everything" in [t["name"] for t in seen.json()["tools"]]
