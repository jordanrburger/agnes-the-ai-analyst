from __future__ import annotations

import json

import pytest

from src.repositories import audit_repo, mcp_sources_repo, tool_registry_repo, user_groups_repo
from src.repositories.tool_registry import PASSTHROUGH

SCHEMA = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
SECRET_DESCRIPTION = "internal wording that must not reach the audit trail"
TOOL_ID = "upd-src.search"


def _obj(value):
    return json.loads(value) if isinstance(value, str) else value


def _hdr(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _seed() -> None:
    mcp_sources_repo().upsert(
        id="upd-src",
        name="upd-src-name",
        transport="http",
        url="https://upstream.example.com/upd",
    )
    tool_registry_repo().upsert(
        tool_id=TOOL_ID,
        source_id="upd-src",
        original_name="search",
        exposed_name="search",
        mode=PASSTHROUGH,
        enabled=True,
        mutating=True,
        input_schema=SCHEMA,
        description="old",
    )


def test_partial_update_keeps_schema_and_grants(seeded_app_both):
    client = seeded_app_both["client"]
    _seed()
    everyone = user_groups_repo().get_by_name("Everyone")
    granted = client.post(
        f"/api/admin/mcp-tools/{TOOL_ID}/grants",
        json={"group_id": everyone["id"]},
        headers=_hdr(seeded_app_both),
    )
    assert granted.status_code == 200, granted.text

    r = client.put(f"/api/admin/mcp-tools/{TOOL_ID}", json={"mutating": False}, headers=_hdr(seeded_app_both))
    assert r.status_code == 200, r.text

    stored = client.get(f"/api/admin/mcp-tools/{TOOL_ID}", headers=_hdr(seeded_app_both)).json()
    assert stored["mutating"] is False
    assert stored["input_schema"] == SCHEMA
    assert stored["description"] == "old"
    assert everyone["id"] in [g["group_id"] for g in stored["grant_rows"]]


def test_update_audit_records_changed_fields_without_content(seeded_app_both):
    client = seeded_app_both["client"]
    _seed()
    r = client.put(
        f"/api/admin/mcp-tools/{TOOL_ID}",
        json={"mutating": False, "description": SECRET_DESCRIPTION, "input_schema": {"type": "object"}},
        headers=_hdr(seeded_app_both),
    )
    assert r.status_code == 200, r.text

    rows, _ = audit_repo().query(action="mcp_tool.update", limit=10)
    assert len(rows) == 1
    assert SECRET_DESCRIPTION not in str(rows[0])
    assert _obj(rows[0]["params_before"])["before"]["mutating"] is True
    after = _obj(rows[0]["params"])["after"]
    assert after["mutating"] is False
    assert after["changed_fields"] == ["description", "input_schema", "mutating"]


def test_unchanged_value_is_not_reported_as_changed(seeded_app_both):
    client = seeded_app_both["client"]
    _seed()
    r = client.put(f"/api/admin/mcp-tools/{TOOL_ID}", json={"mutating": True}, headers=_hdr(seeded_app_both))
    assert r.status_code == 200, r.text
    rows, _ = audit_repo().query(action="mcp_tool.update", limit=10)
    assert _obj(rows[0]["params"])["after"]["changed_fields"] == []


def test_a_workflow_reads_with_a_tool_only_once_an_admin_marks_it_read_only(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("workflows keep their state in Postgres")
    from app.services.mcp_member_access import register_discovered_tools
    from src.repositories import user_group_members_repo, workflows_repo
    from src.workflows import rights

    client = seeded_app_both["client"]
    mcp_sources_repo().upsert(id="upd-src", name="upd-src-name", transport="http", url="https://upstream.example.com/u")
    [tool_id] = register_discovered_tools(
        "upd-src", [{"name": "list_accounts", "read_only": True, "input_schema": SCHEMA}], source_name="upd-src-name"
    )
    everyone = user_groups_repo().get_by_name("Everyone")["id"]
    user_group_members_repo().add_member("analyst1", everyone, source="system_seed")
    tool_registry_repo().add_grant(tool_id, everyone)

    def gap():
        with workflows_repo().engine.connect() as conn:
            return rights.read_tool_gap(conn, "upd-src", "analyst1", "list_accounts")

    assert tool_registry_repo().get(tool_id)["mutating"] is False
    assert "not marked read-only by an admin" in gap()
    for mutating, readable in ((False, True), (True, False)):
        r = client.put(f"/api/admin/mcp-tools/{tool_id}", json={"mutating": mutating}, headers=_hdr(seeded_app_both))
        assert r.status_code == 200, r.text
        assert (gap() is None) is readable
