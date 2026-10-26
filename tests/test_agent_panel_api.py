from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    from app import switches

    real_switch_value = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "agent_panel" else real_switch_value(name)
    )
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.repositories.users import UserRepository

    conn = get_system_db()
    for uid, name in (("owner1", "Owner"), ("recipient1", "Recipient"), ("stranger1", "Stranger"), ("admin1", "Admin")):
        UserRepository(conn).create(id=uid, email=f"{uid}@test.com", name=name)
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in ("owner1", "recipient1", "stranger1", "admin1"):
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admin_group["id"], source="system_seed")

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="owner1",
        name="Pipeline digest",
        slug="pipeline-digest",
        role="Digests the pipeline",
        description="Reads the pipeline every morning",
    )
    sharing = user_groups_repo().create(name="Sales", created_by="owner1")
    user_group_members_repo().add_member("recipient1", sharing["id"], source="admin", added_by="owner1")
    resource_grants_repo().create(sharing["id"], "agent", agent_id, assigned_by="owner1")

    return {
        "client": TestClient(shared_app),
        "agent_id": agent_id,
        "tokens": {
            uid: create_access_token(uid, f"{uid}@test.com") for uid in ("owner1", "recipient1", "stranger1", "admin1")
        },
    }


def _panel(env, user: str, agent_id: str | None = None):
    return env["client"].get(f"/api/v1/agents/{agent_id or env['agent_id']}/panel", headers=_auth(env["tokens"][user]))


def test_owner_gets_management_and_the_about_details(env):
    res = _panel(env, "owner1")
    assert res.status_code == 200
    body = res.json()
    assert body["relation"] == "owner"
    assert body["kind"] == "built"
    assert body["role"] == "Digests the pipeline"
    assert body["can_manage"] is True
    assert body["builder_path"] == f"/agents/build?open={env['agent_id']}"
    assert body["tabs"] == ["about", "schedules"]


def test_recipient_gets_details_and_never_management_or_channel_names(env):
    body = _panel(env, "recipient1").json()
    assert body["relation"] == "recipient"
    assert body["role"] == "Digests the pipeline"
    assert body["owner_name"] == "Owner"
    assert body["can_manage"] is False
    assert body["builder_path"] is None
    assert body["personal_settings_path"] is None
    assert body["channels"] == []
    assert body["other_channel_count"] == 0
    assert body["tabs"] == ["about"]


def test_someone_with_no_grant_gets_the_agent_not_found_answer(env):
    res = _panel(env, "stranger1")
    assert res.status_code == 404
    assert res.json()["detail"]["code"] == "agent_not_found"


def test_admin_inspects_without_management_of_someone_elses_agent(env):
    body = _panel(env, "admin1").json()
    assert body["relation"] == "admin"
    assert body["can_manage"] is False
    assert body["builder_path"] is None
    assert body["tabs"] == ["about"]


def test_unknown_agent_is_not_found_for_everyone(env):
    assert _panel(env, "owner1", str(uuid.uuid4())).status_code == 404


def test_owner_schedules_stay_hidden_from_everyone_but_the_owner(env):
    from src.repositories import agent_schedules_repo

    agent_schedules_repo().create(
        id=str(uuid.uuid4()),
        agent_id=env["agent_id"],
        name="Morning digest",
        schedule="daily 07:00",
        prompt="Summarize",
        enabled=True,
    )
    headers = {user: _auth(token) for user, token in env["tokens"].items()}
    client = env["client"]
    assert len(client.get("/api/v1/agent-schedules", headers=headers["owner1"]).json()["data"]) == 1
    for viewer in ("recipient1", "admin1", "stranger1"):
        assert client.get("/api/v1/agent-schedules", headers=headers[viewer]).json()["data"] == []
        assert client.get("/api/v1/agents/pipeline-digest/schedules", headers=headers[viewer]).status_code == 404


def test_instructions_tab_follows_the_switch_and_the_viewer(env, monkeypatch):
    from src.standing_instructions import settings

    assert "instructions" not in _panel(env, "owner1").json()["tabs"]
    monkeypatch.setattr(settings, "enabled", lambda: True)
    assert "instructions" not in _panel(env, "owner1").json()["tabs"]
    monkeypatch.setattr("app.api.agent_panel.use_pg", lambda: True)
    assert "instructions" in _panel(env, "owner1").json()["tabs"]
    assert "instructions" in _panel(env, "recipient1").json()["tabs"]
    assert "instructions" not in _panel(env, "admin1").json()["tabs"]
    assert _panel(env, "stranger1").status_code == 404


def test_panel_refuses_with_a_typed_404_while_the_switch_is_off(env, monkeypatch):
    from app import switches

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    res = _panel(env, "owner1")
    assert res.status_code == 404
    assert res.json()["detail"]["code"] == "agent_panel_disabled"
