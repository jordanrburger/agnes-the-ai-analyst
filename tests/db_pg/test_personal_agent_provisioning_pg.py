from __future__ import annotations

import pytest
import sqlalchemy as sa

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
    from src.personal_agent.provisioning import (
        AGENT_INSTRUCTIONS,
        PREVIOUS_AGENT_INSTRUCTIONS,
        ensure_personal_agent,
        repair_instructions,
        run_provision_job,
    )
    from src.repositories import agents_repo, personal_agents_repo

    first = ensure_personal_agent("owner1")
    second = ensure_personal_agent("owner1")
    assert first["agent_id"] == second["agent_id"]
    agent = agents_repo().get_by_id(first["agent_id"])
    assert agent["owner_user_id"] == "owner1"
    assert agent["memory_write_mode"] == "off"
    assert agent["is_default"] is False
    assert agent["model"] is None
    assert agent["system_prompt"] == AGENT_INSTRUCTIONS
    agents_repo().update(first["agent_id"], system_prompt=" ")
    assert repair_instructions() == 1
    assert agents_repo().get_by_id(first["agent_id"])["system_prompt"] == AGENT_INSTRUCTIONS
    assert repair_instructions() == 0
    agents_repo().update(first["agent_id"], system_prompt=PREVIOUS_AGENT_INSTRUCTIONS[-1])
    assert repair_instructions() == 1
    assert agents_repo().get_by_id(first["agent_id"])["system_prompt"] == AGENT_INSTRUCTIONS
    agents_repo().update(first["agent_id"], system_prompt=PREVIOUS_AGENT_INSTRUCTIONS[-1] + " Be brief.")
    assert repair_instructions() == 0
    agents_repo().update(first["agent_id"], system_prompt="My own words.")
    assert repair_instructions() == 0
    assert agents_repo().get_by_id(first["agent_id"])["system_prompt"] == "My own words."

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


def test_provisioning_takes_the_first_free_slug(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import agents_repo

    for index, slug in enumerate(("artifact-agent", "artifact-agent-2")):
        agents_repo().create(id=f"taken-{index}", owner_user_id="owner1", name="Mine", slug=slug)
    agents_repo().soft_delete("taken-1")

    binding = ensure_personal_agent("owner1")

    created = agents_repo().get_by_id(binding["agent_id"])
    assert created["slug"] not in ("artifact-agent", "artifact-agent-2")
    assert created["slug"].startswith("artifact-agent-")


def test_sweep_provisions_people_who_follow_without_an_agent(state_backend, monkeypatch, pg_engine):
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from tests.db_pg._personal_agent_wake_util import PERSON, build_world, make_artifact, rows

    svc = build_world(state_backend, monkeypatch, pg_engine)
    artifact = make_artifact(svc)
    from src.personal_agent.batches import sweep
    from src.repositories import artifact_follows_repo

    follows = artifact_follows_repo()
    with follows.engine.begin() as conn:
        follows.upsert(
            conn,
            user_id=PERSON,
            artifact_id=artifact["id"],
            source="manual",
            expires_at=None,
            now=datetime.now(UTC),
        )
        conn.execute(sa.text("DELETE FROM personal_agents WHERE user_id = :uid"), {"uid": PERSON})
        conn.execute(sa.text("DELETE FROM jobs WHERE kind = 'personal-agent-provision'"))

    sweep(datetime.now(UTC))

    queued = rows(pg_engine, "SELECT payload_json FROM jobs WHERE kind = 'personal-agent-provision'")
    assert any(PERSON in str(job["payload_json"]) for job in queued)


def test_pending_share_request_for_a_personal_agent_cannot_be_approved(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import resource_grants_repo, share_requests_repo

    agent_id = ensure_personal_agent("owner1")["agent_id"]
    request = share_requests_repo().create(
        resource_type="agent", resource_id=agent_id, requested_group_id=env["group_id"], requested_by="owner1"
    )

    decided = client.patch(
        f"/api/admin/share-requests/{request['id']}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )

    assert decided.status_code == 409
    assert decided.json()["detail"] == "personal_agent_not_shareable"
    assert [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == agent_id] == []


AUDIENCE_TABLE = [
    ([], [], "exclude", "owner1", True),
    ("Pilot", [], "exclude", "owner1", True),
    (["Pilot"], [], "exclude", "grantee1", False),
    ([], ["C6-GROUP"], "exclude", "owner1", False),
    ([], ["c6-group"], "exclude", "nobody-in-groups", True),
    (["pilot"], ["c6-group"], "exclude", "owner1", False),
    (["pilot"], ["c6-group"], "include", "owner1", True),
    (["pilot"], ["c6-group"], "include", "grantee1", False),
    ([], ["c6-group"], "include", "owner1", False),
    (["pilot"], ["c6-group"], "bogus", "owner1", False),
    (["ghost"], [], "exclude", "owner1", False),
    ([], ["ghost"], "exclude", "owner1", True),
]


def test_audience_truth_table(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.personal_agent.audience import audience_decision
    from src.repositories import user_group_members_repo, user_groups_repo
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    pilot = user_groups_repo().create(name="Pilot", created_by="admin1")
    user_group_members_repo().add_member("owner1", pilot["id"], source="admin", added_by="admin1")
    settings = setting_overrides(monkeypatch)
    for include, exclude, precedence, user_id, expected in AUDIENCE_TABLE:
        settings.update(include_groups=include, exclude_groups=exclude, group_precedence=precedence)
        verdict = audience_decision(user_id)
        assert verdict == ((True, None) if expected else (False, "audience")), (include, exclude, precedence, user_id)


def test_person_outside_the_audience_is_never_provisioned(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.personal_agent.provisioning import (
        PersonalAgentUnavailable,
        enqueue_provision,
        ensure_personal_agent,
        run_provision_job,
    )
    from src.repositories import personal_agents_repo
    from tests.db_pg._personal_agent_wake_util import setting_overrides

    setting_overrides(monkeypatch)["exclude_groups"] = ["c6-group"]

    with pytest.raises(PersonalAgentUnavailable):
        ensure_personal_agent("owner1")
    enqueue_provision(["owner1"])
    assert run_provision_job({"user_id": "owner1"}) == {"skipped": True}
    assert personal_agents_repo().get("owner1") is None
    with pg_engine.connect() as conn:
        queued = conn.execute(sa.text("SELECT COUNT(*) FROM jobs WHERE kind = 'personal-agent-provision'")).scalar()
    assert queued == 0


def test_service_account_never_gets_a_personal_agent(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    from src.personal_agent.audience import audience_decision
    from src.personal_agent.provisioning import PersonalAgentUnavailable, ensure_personal_agent
    from src.repositories import personal_agents_repo, users_repo

    users_repo().create_service_account(id="svc1", email="svc1@service.local", name="Bot")

    assert audience_decision("svc1") == (False, "service_account")
    with pytest.raises(PersonalAgentUnavailable):
        ensure_personal_agent("svc1")
    assert personal_agents_repo().get("svc1") is None
