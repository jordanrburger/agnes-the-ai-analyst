from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.agent_tasks.commands import TaskRefusal

PERSON = "analyst1"


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent handoffs are Postgres-only")
    from app import switches
    from app.chat import agent_jobs
    from src.repositories import (
        agents_repo,
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        name: True
        for name in (
            "agent_handoffs",
            "agent_handoff_chains",
            "autonomous_agent",
            "agent_conversations",
            "agent_topics",
            "agent_job_durable_runs",
            "agent_surface_parity",
        )
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    users_repo().create(id="sharer1", email="sharer@test.com", name="Sharer")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (PERSON, "sharer1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    pipeline, deals = str(uuid.uuid4()), str(uuid.uuid4())
    agents_repo().create(id=pipeline, owner_user_id=PERSON, name="Pipeline Watch", slug="pipeline", status="ready")
    agents_repo().create(id=deals, owner_user_id="sharer1", name="Deal Desk", slug="deal-desk", status="ready")
    resource_grants_repo().create(everyone["id"], "agent", deals, assigned_by="test")
    session = chat_session_repo().create_session(
        user_email=users_repo().get_by_id(PERSON)["email"], surface=Surface.API, agent_id=pipeline
    )
    return SimpleNamespace(
        pipeline=pipeline, deals=deals, session_id=session.id, flags=flags, client=seeded_app_both["client"]
    )


def _task_state(handoff_id: str) -> str | None:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT t.state FROM agent_handoffs h JOIN agent_tasks t ON t.id = h.to_task_id WHERE h.id = :h"),
            {"h": handoff_id},
        ).scalar()


def test_the_person_allows_a_pair_of_agents_once_and_only_they_can(world):
    from src.agent_handoffs import service

    first = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Acme deal."
    )

    assert first["status"] == "needs_permission"
    assert first["session_id"] != world.session_id
    assert "not this chat" in first["message"]
    assert f"/chat?session={first['session_id']}" in first["message"]
    assert _task_state(first["handoff_id"]) is None
    with pytest.raises(TaskRefusal) as refused:
        service.decide_permission(first["handoff_id"], "sharer1", allow=True)
    assert refused.value.code == "handoff_not_found"

    assert service.decide_permission(first["handoff_id"], PERSON, allow=True)["state"] == "working"
    assert _task_state(first["handoff_id"]) == "queued"

    second = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Beta deal."
    )
    assert second["status"] == "handed_off"
    assert _task_state(second["handoff_id"]) == "queued"


def test_a_handoff_back_to_an_agent_already_in_the_chain_is_refused(world):
    from src.agent_handoffs import service

    parent = {"from_agent_id": "a", "to_agent_id": "b", "chain_agent_ids": ["a", "b"]}

    assert service._chain_of(parent, {"id": "b"}, {"id": "c"}) == ["a", "b", "c"]
    with pytest.raises(TaskRefusal) as refused:
        service._chain_of(parent, {"id": "b"}, {"id": "a"})
    assert refused.value.code == "handoff_loop"


def test_stop_stops_every_agent_in_the_chain(world):
    from src.agent_handoffs import service

    started = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Acme deal."
    )
    service.decide_permission(started["handoff_id"], PERSON, allow=True)
    running = service.chain_view(started["handoff_id"], PERSON)
    assert running["status"] == "working" and running["stoppable"] is True

    view = service.stop_chain(started["handoff_id"], PERSON)

    assert view["status"] == "stopped" and view["stoppable"] is False
    assert [a["name"] for a in view["agents"]] == ["Pipeline Watch", "Deal Desk"]
    assert all(a["openable"] for a in view["agents"])
    assert _task_state(started["handoff_id"]) == "cancelled"
    from src.db_pg import get_engine

    with get_engine().begin() as conn, pytest.raises(TaskRefusal) as late:
        service._lock_live_parent_on(conn, service._repo().get(started["handoff_id"]))
    assert late.value.code == "handoff_chain_stopped"


def test_stopping_a_chain_still_waiting_for_permission_reads_as_stopped(world):
    from src.agent_handoffs import service

    pending = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Gamma deal."
    )

    assert service.stop_chain(pending["handoff_id"], PERSON)["status"] == "stopped"


def test_the_default_assistant_is_named_by_the_brand_in_handoffs(world):
    from app.instance_config import get_instance_brand_short
    from src.agent_exchanges.service import agent_label as exchange_label
    from src.agent_handoffs.service import agent_label

    default = {"name": "Default", "slug": "default", "is_default": True}
    assert agent_label(default) == exchange_label(default) == get_instance_brand_short()
    assert agent_label({"name": "Pipeline Watch", "is_default": False}) == "Pipeline Watch"


def _connector(user_id: str = PERSON) -> dict[str, str]:
    from src.repositories import users_repo
    from tests.helpers.auth import mint_mcp_oauth_token

    return {"Authorization": f"Bearer {mint_mcp_oauth_token(user_id, users_repo().get_by_id(user_id)['email'])}"}


def _sandbox(session_id: str) -> dict[str, str]:
    from app.auth.access import mint_session_jwt
    from src.repositories import users_repo

    return {"Authorization": f"Bearer {mint_session_jwt(users_repo().get_by_id(PERSON)['email'], session_id)}"}


def test_the_person_s_connector_reads_stops_and_declines_chains_but_never_allows(world):
    from src.agent_handoffs import service

    first = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Acme deal."
    )
    second = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Beta deal."
    )
    client, own = world.client, _connector()

    listed = client.get("/api/v1/agent-handoff-chains", headers=own)
    assert listed.status_code == 200, listed.text
    assert {c["chain_id"] for c in listed.json()["data"]} >= {first["handoff_id"], second["handoff_id"]}
    assert (
        client.get(f"/api/v1/agent-handoff-chains/{first['handoff_id']}", headers=_connector("sharer1")).status_code
        == 404
    )
    assert client.post(f"/api/v1/agent-handoffs/{first['handoff_id']}/allow", headers=own).status_code == 403
    assert client.post(f"/api/v1/agent-handoffs/{first['handoff_id']}/deny", headers=own).json()["state"] == "denied"
    assert (
        client.post(f"/api/v1/agent-handoff-chains/{second['handoff_id']}/stop", headers=own).json()["status"]
        == "stopped"
    )


def test_an_agent_run_cannot_read_stop_or_decline_chains(world):
    from src.agent_handoffs import service

    pending = service.hand_off(
        session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price the Gamma deal."
    )
    client, sandbox = world.client, _sandbox(world.session_id)

    assert client.get("/api/v1/agent-handoff-chains", headers=sandbox).status_code == 403
    assert client.post(f"/api/v1/agent-handoffs/{pending['handoff_id']}/deny", headers=sandbox).status_code == 403
    assert client.post(f"/api/v1/agent-handoff-chains/{pending['handoff_id']}/stop", headers=sandbox).status_code == 403
    assert service.chain_view(pending["handoff_id"], PERSON)["status"] == "waiting_for_permission"


def test_without_the_parity_switch_a_connector_cannot_read_chains(world):
    world.flags["agent_surface_parity"] = False

    assert world.client.get("/api/v1/agent-handoff-chains", headers=_connector()).status_code == 403


def test_unanswered_permission_requests_stop_blocking_handoffs_after_the_wait_window(world):
    from src.agent_handoffs import service, settings
    from src.db_pg import get_engine

    def ask() -> dict:
        return service.hand_off(
            session_id=world.session_id, caller_user_id=PERSON, agent_ref="Deal Desk", goal="Price a deal."
        )

    for _ in range(settings.max_open()):
        assert ask()["status"] == "needs_permission"
    with pytest.raises(TaskRefusal) as blocked:
        ask()
    assert blocked.value.code == "handoff_limit_open"

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_handoffs SET created_at = created_at - make_interval(hours => :h)"),
            {"h": settings.wait_hours() + 1},
        )

    fresh = ask()
    assert fresh["status"] == "needs_permission"
    for row in service._repo().list_for(owner_user_id=PERSON, agent_id=world.pipeline, limit=10):
        if row["id"] != fresh["handoff_id"]:
            service.decide_permission(row["id"], PERSON, allow=True)
    with pytest.raises(TaskRefusal) as over:
        service.decide_permission(fresh["handoff_id"], PERSON, allow=True)
    assert over.value.code == "handoff_limit_open"
    started = next(
        r
        for r in service._repo().list_for(owner_user_id=PERSON, agent_id=world.pipeline, limit=10)
        if r["state"] == "working"
    )
    assert service.decide_permission(started["id"], PERSON, allow=True)["changed"] is False
