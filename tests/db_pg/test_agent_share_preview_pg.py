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

    r = client.get(
        f"/api/admin/agents/agent-pv/share-preview?group_id={env['group_id']}", headers=_auth(admin_token)
    )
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
