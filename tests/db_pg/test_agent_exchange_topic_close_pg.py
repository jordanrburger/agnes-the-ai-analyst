from __future__ import annotations

import contextlib
import uuid

import pytest
import sqlalchemy as sa

ASKER_ID = "analyst1"


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent exchanges are Postgres-only")
    from app import switches
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        name: True
        for name in (
            "agent_exchanges",
            "chat_channels",
            "autonomous_agent",
            "agent_conversations",
            "agent_topics",
            "agent_job_durable_runs",
        )
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (ASKER_ID, "owner1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    asker_agent, owner_agent = str(uuid.uuid4()), str(uuid.uuid4())
    agents_repo().create(id=asker_agent, owner_user_id=ASKER_ID, name="Asks", slug="asks", status="ready")
    agents_repo().create(id=owner_agent, owner_user_id="owner1", name="Answers", slug="answers", status="ready")
    return seeded_app_both, asker_agent, owner_agent


def test_closing_the_asking_topic_withdraws_its_question_and_stops_check_ins(world):
    from src.agent_exchanges import service
    from src.db_pg import get_engine

    app, asker_agent, owner_agent = world
    headers = {"Authorization": f"Bearer {app['analyst_token']}"}
    service.set_policy(owner_user_id="owner1", actor_user_id="owner1", agent_ref=None, agent_id=owner_agent)
    topic = app["client"].post(f"/api/v1/agents/{asker_agent}/topics", json={"title": "Team dinner"}, headers=headers)
    assert topic.status_code == 201, topic.text
    topic_id = topic.json()["session_id"]
    asked = service.ask(
        session_id=topic_id,
        caller_user_id=ASKER_ID,
        colleague_email="owner@test.com",
        question="Is Owner free on Thursday evening?",
        why="booking the team dinner",
    )

    closed = app["client"].patch(f"/api/v1/agent-threads/{topic_id}", json={"closed": True}, headers=headers)

    assert closed.status_code == 200, closed.text
    with get_engine().connect() as conn:
        state, checkin_at = conn.execute(
            sa.text("SELECT state, checkin_at FROM agent_exchanges WHERE id = :i"), {"i": asked["exchange_id"]}
        ).one()
        answer_task = conn.execute(
            sa.text(
                "SELECT t.state FROM agent_tasks t JOIN agent_exchanges e ON e.answer_task_id = t.id WHERE e.id = :i"
            ),
            {"i": asked["exchange_id"]},
        ).scalar_one()
    assert state == "cancelled" and checkin_at is None
    assert answer_task in ("done", "cancelled")
