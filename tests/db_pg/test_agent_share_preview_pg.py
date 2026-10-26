"""The share-preview endpoint on both app-state backends."""

from __future__ import annotations

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _duckdb_client, _make_owner_and_group, _pg_client


def _world(client, env):
    from src.repositories import agents_repo, data_packages_repo, resource_grants_repo, table_registry_repo

    table_registry_repo().register(id="t_a", name="alpha")
    pkg = data_packages_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="owner1"
    )
    data_packages_repo().add_table(pkg, "t_a", added_by="owner1")
    resource_grants_repo().create(env["group_id"], "data_package", pkg, assigned_by="owner1")
    agent = agents_repo().create(
        id="agent-pv",
        owner_user_id="owner1",
        name="Analyst",
        slug="analyst",
        status="ready",
        tables_mode="selected",
        plugins_mode="selected",
        connections_mode="selected",
        memory_mode="selected",
    )
    agents_repo().set_scope("agent-pv", [("data_package", pkg)])
    return agent, pkg


@pytest.mark.parametrize("backend", ["pg", "duckdb"])
def test_share_preview_resolves_items_on_both_backends(tmp_path, monkeypatch, pg_engine, backend):
    make = _pg_client if backend == "pg" else _duckdb_client
    client, admin_token = make(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _, pkg = _world(client, env)

    r = client.get(f"/api/admin/agents/agent-pv/share-preview?group_id={env['group_id']}", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(i["type"], i["id"], i["group_has"]) for i in body["items"]] == [("data_package", pkg, True)]
    assert body["items"][0]["detail"] == "1 table"
    assert body["items"][0]["tables"] == ["alpha"]
    assert body["items"][0]["table_count"] == 1
    assert body["flags"] == []

    nope = client.get("/api/admin/agents/missing/share-preview?group_id=x", headers=_auth(admin_token))
    assert nope.status_code == 404
    forbidden = client.get(
        f"/api/admin/agents/agent-pv/share-preview?group_id={env['group_id']}", headers=_auth(env["owner_token"])
    )
    assert forbidden.status_code == 403


@pytest.mark.parametrize("backend", ["pg", "duckdb"])
def test_share_preview_all_lifts_the_open_area_cap(tmp_path, monkeypatch, pg_engine, backend):
    import app.services.agent_share_preview as svc
    from src.repositories import agents_repo, data_packages_repo, resource_grants_repo

    make = _pg_client if backend == "pg" else _duckdb_client
    client, admin_token = make(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _world(client, env)
    pkg2 = data_packages_repo().create(
        name="Ops", slug="ops", description=None, icon=None, color=None, created_by="owner1"
    )
    resource_grants_repo().create(env["group_id"], "data_package", pkg2, assigned_by="owner1")
    agents_repo().update("agent-pv", tables_mode="all")
    monkeypatch.setattr(svc, "EVERYTHING_CAP", 1)

    url = f"/api/admin/agents/agent-pv/share-preview?group_id={env['group_id']}"
    capped = client.get(url, headers=_auth(admin_token)).json()
    assert len(capped["items"]) == 1
    assert capped["truncated"] == {"data": 1}
    full = client.get(url + "&all=1", headers=_auth(admin_token)).json()
    assert len(full["items"]) == 2
    assert full["truncated"] == {}


def test_list_row_and_panel_agree_on_counts_severity_and_people(tmp_path, monkeypatch, pg_engine):
    """The inventory's pending row and the share preview come from one
    definition, so the numbers the list, the panel and the dialog show match."""
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _world(client, env)
    # Make something new for the group: another package it does not hold.
    from src.repositories import agents_repo, data_packages_repo, resource_grants_repo, table_registry_repo

    table_registry_repo().register(id="t_b", name="beta")
    extra = data_packages_repo().create(
        name="Ops", slug="ops", description=None, icon=None, color=None, created_by="owner1"
    )
    data_packages_repo().add_table(extra, "t_b", added_by="owner1")
    pkgs = [p for p in data_packages_repo().list(limit=100) if p["slug"] in ("finance", "ops")]
    scope = [("data_package", p["id"]) for p in pkgs]
    agents_repo().set_scope("agent-pv", scope)
    put = client.put(
        "/api/sharing/agent/agent-pv", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    assert put.status_code == 202, put.text

    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    row = next(r for r in inventory["rows"] if r["id"] == "agent-pv")
    pending = row["pending_shares"][0]
    preview = client.get(
        f"/api/admin/agents/agent-pv/share-preview?group_id={env['group_id']}", headers=_auth(admin_token)
    ).json()
    na = preview["summary"]["new_access"]
    assert (pending["new_count"], pending["total_count"], pending["memory_count"]) == (
        na["new_count"],
        na["total_count"],
        na["memory_count"],
    )
    assert pending["severity"] == preview["severity"]
    assert pending["severity_reasons"] == preview["severity_reasons"]
    assert pending["why"] == preview["why"]
    assert pending["member_count"] == preview["summary"]["who"]["people"] == 1


@pytest.mark.parametrize("backend", ["pg", "duckdb"])
def test_reach_lists_an_attached_connection_the_owner_has_no_tools_on_yet(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import agents_repo, mcp_sources_repo

    make = _pg_client if backend == "pg" else _duckdb_client
    client, _admin_token = make(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _, pkg = _world(client, env)
    mcp_sources_repo().upsert(id="src_notion", name="Notion", transport="http", url="https://mcp.example.com/mcp")
    agents_repo().set_scope("agent-pv", [("data_package", pkg), ("connection", "src_notion")])

    r = client.get("/api/v1/agents/agent-pv/reach", headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
    shown = {(i["type"], i["id"]) for area in r.json()["areas"] for i in area["items"]}
    assert shown == {("data_package", pkg), ("connection", "src_notion")}
