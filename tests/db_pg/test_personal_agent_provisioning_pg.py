from __future__ import annotations

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _make_owner_and_group, _pg_client

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "personal_artifact_agent" else real(name)
    )


def test_provisioning_is_idempotent_and_keeps_pause(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.personal_agent.provisioning import ensure_personal_agent, run_provision_job
    from src.repositories import agents_repo, personal_agents_repo

    first = ensure_personal_agent("owner1")
    second = ensure_personal_agent("owner1")
    assert first["agent_id"] == second["agent_id"]
    agent = agents_repo().get_by_id(first["agent_id"])
    assert agent["owner_user_id"] == "owner1"
    assert agent["memory_write_mode"] == "off"
    assert agent["is_default"] is False
    assert agent["model"] == "claude-haiku-4-5"

    personal_agents_repo().set_state("owner1", "paused", "user")
    run_provision_job({"user_id": "owner1"})
    kept = personal_agents_repo().get("owner1")
    assert kept["state"] == "paused"
    assert kept["agent_id"] == first["agent_id"]


def test_personal_agent_cannot_be_shared(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    from src.personal_agent.provisioning import ensure_personal_agent

    agent_id = ensure_personal_agent("owner1")["agent_id"]

    shared = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert shared.status_code == 409
    assert shared.json()["detail"] == "personal_agent_not_shareable"

    granted = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    assert granted.status_code == 409
