from __future__ import annotations

import json

from src.db import get_system_db
from src.repositories import audit_repo, user_groups_repo
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository

SCHEMA = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
SECRET_DESCRIPTION = "internal wording that must not reach the audit trail"
TOOL_ID = "upd-src.search"


def _obj(value):
    return json.loads(value) if isinstance(value, str) else value


def _hdr(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _seed() -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="upd-src",
        name="upd-src-name",
        transport="http",
        url="https://upstream.example.com/upd",
    )
    ToolRegistryRepository(conn).upsert(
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
    conn.close()


def test_partial_update_keeps_schema_and_grants(seeded_app):
    client = seeded_app["client"]
    _seed()
    everyone = user_groups_repo().get_by_name("Everyone")
    granted = client.post(
        f"/api/admin/mcp-tools/{TOOL_ID}/grants",
        json={"group_id": everyone["id"]},
        headers=_hdr(seeded_app),
    )
    assert granted.status_code == 200, granted.text

    r = client.put(f"/api/admin/mcp-tools/{TOOL_ID}", json={"mutating": False}, headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text

    stored = client.get(f"/api/admin/mcp-tools/{TOOL_ID}", headers=_hdr(seeded_app)).json()
    assert stored["mutating"] is False
    assert stored["input_schema"] == SCHEMA
    assert stored["description"] == "old"
    assert everyone["id"] in [g["group_id"] for g in stored["grant_rows"]]


def test_update_audit_records_changed_fields_without_content(seeded_app):
    client = seeded_app["client"]
    _seed()
    r = client.put(
        f"/api/admin/mcp-tools/{TOOL_ID}",
        json={"mutating": False, "description": SECRET_DESCRIPTION, "input_schema": {"type": "object"}},
        headers=_hdr(seeded_app),
    )
    assert r.status_code == 200, r.text

    rows, _ = audit_repo().query(action="mcp_tool.update", limit=10)
    assert len(rows) == 1
    assert SECRET_DESCRIPTION not in str(rows[0])
    assert _obj(rows[0]["params_before"])["before"]["mutating"] is True
    after = _obj(rows[0]["params"])["after"]
    assert after["mutating"] is False
    assert after["changed_fields"] == ["description", "input_schema", "mutating"]


def test_unchanged_value_is_not_reported_as_changed(seeded_app):
    client = seeded_app["client"]
    _seed()
    r = client.put(f"/api/admin/mcp-tools/{TOOL_ID}", json={"mutating": True}, headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    rows, _ = audit_repo().query(action="mcp_tool.update", limit=10)
    assert _obj(rows[0]["params"])["after"]["changed_fields"] == []
