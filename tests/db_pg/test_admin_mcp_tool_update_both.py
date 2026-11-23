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


def _put(seeded_app, body):
    return seeded_app["client"].put(f"/api/admin/mcp-tools/{TOOL_ID}", json=body, headers=_hdr(seeded_app))


def _mark_state(seeded_app):
    client = seeded_app["client"]
    detail = client.get(f"/api/admin/mcp-tools/{TOOL_ID}", headers=_hdr(seeded_app)).json()
    listed = client.get("/api/admin/mcp-tools", params={"source_id": "upd-src"}, headers=_hdr(seeded_app)).json()
    [row] = [t for t in listed if t["tool_id"] == TOOL_ID]
    assert row["admin_read_only"] == detail["admin_read_only"]
    return detail["mutating"], detail["admin_read_only"]


def test_the_read_only_mark_is_set_and_cleared_on_its_own(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("admin_read_only is stored only in Postgres")
    _seed()
    assert _mark_state(seeded_app_both) == (True, False)
    steps = [
        ({"mutating": False}, (False, True)),
        ({"admin_read_only": False}, (False, False)),
        ({"admin_read_only": True}, (False, True)),
        ({"mutating": True}, (True, False)),
        ({"mutating": False, "admin_read_only": False}, (False, False)),
    ]
    for body, expected in steps:
        r = _put(seeded_app_both, body)
        assert r.status_code == 200, r.text
        assert (r.json()["mutating"], r.json()["admin_read_only"]) == expected
        assert _mark_state(seeded_app_both) == expected, body

    _put(seeded_app_both, {"mutating": False})
    _put(seeded_app_both, {"admin_read_only": False})
    rows, _ = audit_repo().query(action="mcp_tool.update", limit=1)
    assert _obj(rows[0]["params_before"])["before"]["admin_read_only"] is True
    after = _obj(rows[0]["params"])["after"]
    assert (after["admin_read_only"], after["mutating"], after["changed_fields"]) == (False, False, ["admin_read_only"])


@pytest.mark.parametrize(
    "first,body",
    [(None, {"admin_read_only": True}), ({"mutating": False}, {"mutating": True, "admin_read_only": True})],
    ids=["mark-alone-on-a-mutating-tool", "mutating-and-mark-together"],
)
def test_a_mutating_tool_cannot_be_marked_read_only(seeded_app_both, state_backend, first, body):
    if state_backend != "pg":
        pytest.skip("admin_read_only is stored only in Postgres")
    _seed()
    if first:
        assert _put(seeded_app_both, first).status_code == 200
    before = _mark_state(seeded_app_both)
    r = _put(seeded_app_both, body)
    assert r.status_code == 409
    assert _mark_state(seeded_app_both) == before


def test_the_duckdb_backend_refuses_the_mark_instead_of_dropping_it(seeded_app_both, state_backend):
    if state_backend != "duckdb":
        pytest.skip("the DuckDB app-state backend has no admin_read_only column")
    _seed()
    r = _put(seeded_app_both, {"admin_read_only": False})
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"
    assert _put(seeded_app_both, {"mutating": False}).status_code == 200
