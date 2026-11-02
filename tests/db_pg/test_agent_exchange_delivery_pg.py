from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

ASKER_ID = "analyst1"


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent exchanges are Postgres-only")
    from app import switches
    from app.chat import agent_jobs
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
    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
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
    return SimpleNamespace(app=seeded_app_both, asker_agent=asker_agent, owner_agent=owner_agent)


def test_a_reply_that_arrives_before_the_run_pauses_is_kept_and_continues_the_task_at_once(world):
    from src.agent_tasks import commands
    from src.db_pg import get_engine
    from src.repositories import agent_tasks_pg as store

    headers = {"Authorization": f"Bearer {world.app['analyst_token']}"}
    topic = world.app["client"].post(
        f"/api/v1/agents/{world.asker_agent}/topics", json={"title": "Invoice"}, headers=headers
    )
    assert topic.status_code == 201, topic.text
    with get_engine().begin() as conn:
        task = store.create_on(
            conn,
            task_id="task_early_reply",
            agent_id=world.asker_agent,
            owner_user_id=ASKER_ID,
            subject_id="invoice:7",
            subject_label="Invoice",
            topic_session_id=topic.json()["session_id"],
            origin_prompt="Check the invoice.",
            state="queued",
            now=datetime.now(UTC),
        )
    assert commands.dispatch_task(task) == "dispatched"
    with get_engine().begin() as conn:
        run_id = conn.execute(
            sa.text("SELECT run_id FROM agent_task_runs WHERE task_id = 'task_early_reply'")
        ).scalar_one()
        assert store.append_note_and_resume_on(conn, "task_early_reply", "The total is 42.", now=datetime.now(UTC))

    receipt = commands.wait_task(run_id=run_id, caller_user_id=ASKER_ID, until="2d", note="Waiting for the total.")

    assert receipt["resumed_at_once"] is True
    with get_engine().connect() as conn:
        note, due, arrived = conn.execute(
            sa.text("SELECT resume_note, next_attempt_at, arrived_note FROM agent_tasks WHERE id = 'task_early_reply'")
        ).one()
    assert "Waiting for the total." in note and "The total is 42." in note
    assert due <= datetime.now(UTC) and arrived is None


def test_a_reply_that_could_not_be_delivered_comes_later_once_and_only_while_the_channel_is_readable(
    world, monkeypatch
):
    from src.agent_exchanges import service
    from src.chat_channels import rules
    from src.db_pg import get_engine

    headers = {"Authorization": f"Bearer {world.app['analyst_token']}"}
    service.set_policy(owner_user_id="owner1", actor_user_id="owner1", agent_ref=None, agent_id=world.owner_agent)
    topic = world.app["client"].post(
        f"/api/v1/agents/{world.asker_agent}/topics", json={"title": "Team dinner"}, headers=headers
    )
    topic_id = topic.json()["session_id"]
    asked = service.ask(
        session_id=topic_id,
        caller_user_id=ASKER_ID,
        colleague_email="owner@test.com",
        question="Is Owner free on Thursday evening?",
        why="booking the team dinner",
    )
    channels = service._channels()
    message = channels.post_agent_message(asked["thread_id"], agent_id=world.owner_agent, body="Yes, from eight.")

    def _broken(*_a, **_k):
        raise RuntimeError("conversation unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(service, "_post_to_owner_on", _broken)
        assert service.fire_watches(asked["thread_id"], message, writer_agent_id=world.owner_agent) == 0
    with monkeypatch.context() as sealed:
        sealed.setattr(rules, "readable_refusal", lambda *_a, **_k: ("channel_sealed", {}))
        assert service.redeliver_replies() == 0

    assert service.redeliver_replies() == 1
    assert service.redeliver_replies() == 0
    with get_engine().connect() as conn:
        posts = conn.execute(
            sa.text("SELECT count(*) FROM chat_messages WHERE session_id = :s AND content LIKE :c"),
            {"s": topic_id, "c": "%Yes, from eight.%"},
        ).scalar_one()
    assert posts == 1


def test_only_what_the_owner_wrote_after_the_question_can_be_sent_as_their_own_words(monkeypatch):
    from src.agent_exchanges import service

    asked_at = datetime.now(UTC)
    earlier = {"role": "user", "content": "My salary is 90k.", "created_at": asked_at - timedelta(hours=1)}
    later = {"role": "user", "content": "Free from eight.", "created_at": asked_at + timedelta(minutes=1)}
    repo = SimpleNamespace(session_messages=lambda _session, limit: [earlier, later])
    monkeypatch.setattr(service, "_repo", lambda: repo)
    row = {"created_at": asked_at, "draft": None, "options": []}

    assert service._verbatim_source(row, "session", "My salary is 90k.") is None
    assert service._verbatim_source(row, "session", "Free from eight.") == "owner_words"
