from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    grp = UserGroupsRepository(conn).create(name="conn-builders", description="test")
    UserGroupMembersRepository(conn).add_member("owner1", grp["id"], source="admin", added_by="test")
    for source_id in ("asana", "jira"):
        sources.upsert(id=source_id, name=source_id, transport="stdio", command="/bin/true", args=[])
        tools.upsert(
            tool_id=f"{source_id}.lookup",
            source_id=source_id,
            original_name="lookup",
            exposed_name="lookup",
            mode=PASSTHROUGH,
            description="test",
        )
        tools.add_grant(f"{source_id}.lookup", grp["id"])
    sources.upsert(id="secret", name="secret", transport="stdio", command="/bin/true", args=[])
    tools.upsert(
        tool_id="secret.lookup",
        source_id="secret",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="test",
    )
    conn.close()

    return {
        "client": TestClient(shared_app),
        "token": create_access_token("owner1", "owner@test.com"),
    }


def _scope_connections(agent_id: str) -> set:
    from src.repositories import agents_repo

    return {i["item_id"] for i in agents_repo().get_scope(agent_id) if i["item_type"] == "connection"}


def _create(env, **body):
    r = env["client"].post("/api/v1/agents", json={"name": "Ticketer", **body}, headers=_auth(env["token"]))
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_create_with_connections_writes_scope_and_serializes(env):
    created = _create(env, connections=["asana"])
    assert created["connections"] == ["asana"]
    assert _scope_connections(created["id"]) == {"asana"}

    got = env["client"].get(f"/api/v1/agents/{created['id']}", headers=_auth(env["token"])).json()
    assert got["connections"] == ["asana"]


def test_update_replaces_connections_when_sent(env):
    created = _create(env, connections=["asana"])
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}",
        json={"connections": ["jira"]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["connections"] == ["jira"]
    assert _scope_connections(created["id"]) == {"jira"}


def test_empty_list_clears_connections(env):
    created = _create(env, connections=["asana"])
    r = env["client"].put(f"/api/v1/agents/{created['id']}", json={"connections": []}, headers=_auth(env["token"]))
    assert r.status_code == 200, r.text
    assert _scope_connections(created["id"]) == set()


def test_unsent_connections_are_preserved_across_a_builder_save(env, chat_setup_off):
    created = _create(env, connections=["asana"])
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}", json={"plugins": ["some-plugin"]}, headers=_auth(env["token"])
    )
    assert r.status_code == 200, r.text
    assert _scope_connections(created["id"]) == {"asana"}
    assert r.json()["connections"] == ["asana"]


def test_non_admin_cannot_attach_a_source_they_cannot_reach(env):
    r = env["client"].post(
        "/api/v1/agents",
        json={"name": "Sneaky", "connections": ["secret"]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 403, r.text
    assert "scope_item_not_accessible" in r.text


def test_unknown_source_id_is_not_scoped(env):
    created = _create(env, connections=["asana", "does-not-exist"])
    assert _scope_connections(created["id"]) == {"asana"}


def test_refused_connection_on_create_leaves_no_agent(env):
    r = env["client"].post(
        "/api/v1/agents", json={"name": "Orphan", "connections": ["secret"]}, headers=_auth(env["token"])
    )
    assert r.status_code == 403, r.text
    listed = env["client"].get("/api/v1/agents", headers=_auth(env["token"])).json()
    assert "Orphan" not in [a["name"] for a in listed["data"]]


def test_refused_connection_on_update_changes_nothing(env):
    created = _create(env, connections=["asana"])
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}",
        json={"name": "Renamed", "connections": ["secret"]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 403, r.text
    got = env["client"].get(f"/api/v1/agents/{created['id']}", headers=_auth(env["token"])).json()
    assert got["name"] == "Ticketer"
    assert got["connections"] == ["asana"]


def test_card_counts_connections_as_tools(env):
    created = _create(env, connections=["asana", "jira"])
    assert created["card"]["counts"]["tools"] == 2


def test_a_builder_attached_connection_reaches_the_agent_sandbox_filter(env):
    from app.api.mcp_policy import agent_call_authority, connection_scope_ids

    created = _create(env, connections=["asana"])
    authority = agent_call_authority({"id": "owner1", "email": "owner@test.com"}, created["id"])
    assert connection_scope_ids(authority) == frozenset({"asana"})


def test_a_builder_agent_without_connections_reaches_none(env):
    from app.api.mcp_policy import agent_call_authority, connection_scope_ids

    created = _create(env)
    authority = agent_call_authority({"id": "owner1", "email": "owner@test.com"}, created["id"])
    assert connection_scope_ids(authority) == frozenset()


def _lose_access(source_id: str) -> None:
    from src.db import get_system_db
    from src.repositories.tool_registry import ToolRegistryRepository

    conn = get_system_db()
    tools = ToolRegistryRepository(conn)
    for group_id in tools.grants_for_tool(f"{source_id}.lookup"):
        tools.remove_grant(f"{source_id}.lookup", group_id)
    conn.close()


def test_saving_an_unchanged_connection_after_losing_access_is_not_blocked(env):
    created = _create(env, connections=["asana"])
    _lose_access("asana")
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}",
        json={"name": "Renamed", "connections": ["asana"], "knowledge": [], "plugins": []},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed"
    assert _scope_connections(created["id"]) == {"asana"}


def test_adding_a_new_connection_without_access_is_still_refused_by_name(env):
    created = _create(env, connections=["asana"])
    _lose_access("asana")
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}",
        json={"connections": ["asana", "secret"]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "scope_item_not_accessible"
    assert detail["item_id"] == "secret"
    assert detail["item_type"] == "connection"
    assert "'secret'" not in detail["message"]
    assert _scope_connections(created["id"]) == {"asana"}


def test_scope_put_keeps_an_already_attached_connection_after_losing_access(env):
    created = _create(env, connections=["asana"])
    _lose_access("asana")
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "connection", "item_id": "asana"}]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 200, r.text
    r = env["client"].put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "connection", "item_id": "secret"}]},
        headers=_auth(env["token"]),
    )
    assert r.status_code == 403, r.text
