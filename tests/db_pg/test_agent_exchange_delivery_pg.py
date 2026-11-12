from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat.types import Surface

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
            "agent_handoffs",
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


def test_a_run_that_read_what_only_its_owner_may_see_cannot_answer_alone(world):
    from src.agent_exchanges import service
    from src.agent_tasks.commands import TaskRefusal, dispatch_task
    from src.db_pg import get_engine
    from src.repositories import agent_tasks_pg as store
    from src.repositories import chat_session_repo
    from src.source_access.session_audience import claim_private
    from src.source_access.session_origin import AGENT_EXCHANGE_ORIGIN

    service.set_policy(
        owner_user_id="owner1",
        actor_user_id="owner1",
        agent_ref=None,
        agent_id=world.owner_agent,
        approval="when_needed",
    )
    headers = {"Authorization": f"Bearer {world.app['analyst_token']}"}
    topic = world.app["client"].post(
        f"/api/v1/agents/{world.asker_agent}/topics", json={"title": "Salaries"}, headers=headers
    )
    asked = service.ask(
        session_id=topic.json()["session_id"],
        caller_user_id=ASKER_ID,
        colleague_email="owner@test.com",
        question="What does Owner earn?",
        why="benchmarking",
    )
    exchange = service._repo().get(asked["exchange_id"])
    with get_engine().connect() as conn:
        task = store.get_on(conn, exchange["answer_task_id"])
    assert dispatch_task(task) == "dispatched"
    answering = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.API, agent_id=world.owner_agent, origin=AGENT_EXCHANGE_ORIGIN
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agent_runs SET session_id = :s, status = 'running' WHERE id = "
                "(SELECT run_id FROM agent_task_runs WHERE task_id = :t)"
            ),
            {"s": answering.id, "t": task["id"]},
        )
    claim_private(answering.id, SimpleNamespace(user_id="owner1"))

    with pytest.raises(TaskRefusal) as refused:
        service.send_direct(
            session_id=answering.id, caller_user_id="owner1", text="Owner earns 90k.", sources=["payroll"]
        )

    assert refused.value.status == 409 and refused.value.code == "approval_required"
    assert service._repo().get(asked["exchange_id"])["state"] == "asked"
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET private_since = NULL WHERE id = :s"), {"s": answering.id})
    sent = service.send_direct(
        session_id=answering.id, caller_user_id="owner1", text="Rather not say.", sources=["rules"]
    )
    assert sent["status"] == "sent"


def _answering_run(world, exchange_id):
    from src.agent_exchanges import service
    from src.agent_tasks.commands import dispatch_task
    from src.db_pg import get_engine
    from src.repositories import agent_tasks_pg as store
    from src.repositories import chat_session_repo
    from src.source_access.session_origin import AGENT_EXCHANGE_ORIGIN

    exchange = service._repo().get(exchange_id)
    with get_engine().connect() as conn:
        task = store.get_on(conn, exchange["answer_task_id"])
    assert dispatch_task(task) == "dispatched"
    answering = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.API, agent_id=world.owner_agent, origin=AGENT_EXCHANGE_ORIGIN
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agent_runs SET session_id = :s, status = 'running' WHERE id = "
                "(SELECT run_id FROM agent_task_runs WHERE task_id = :t)"
            ),
            {"s": answering.id, "t": task["id"]},
        )
    return answering.id


def test_switching_to_answer_alone_does_not_release_an_answer_asked_while_approval_was_required(world):
    from src.agent_exchanges import service
    from src.agent_tasks.commands import TaskRefusal

    service.set_policy(owner_user_id="owner1", actor_user_id="owner1", agent_ref=None, agent_id=world.owner_agent)
    headers = {"Authorization": f"Bearer {world.app['analyst_token']}"}
    topic = world.app["client"].post(
        f"/api/v1/agents/{world.asker_agent}/topics", json={"title": "Budget"}, headers=headers
    )
    asked = service.ask(
        session_id=topic.json()["session_id"],
        caller_user_id=ASKER_ID,
        colleague_email="owner@test.com",
        question="What is the Q3 budget?",
        why="planning",
    )
    answering = _answering_run(world, asked["exchange_id"])
    service.set_policy(
        owner_user_id="owner1",
        actor_user_id="owner1",
        agent_ref=None,
        agent_id=world.owner_agent,
        approval="when_needed",
    )

    with pytest.raises(TaskRefusal) as refused:
        service.send_direct(session_id=answering, caller_user_id="owner1", text="The budget is 2M.")

    assert refused.value.code == "approval_required"
    assert service._repo().get(asked["exchange_id"])["state"] == "asked"


def test_a_refused_thread_wait_leaves_no_watch_that_could_resume_the_task(world):
    from src.agent_exchanges import service
    from src.agent_tasks import commands
    from src.agent_tasks.commands import TaskRefusal
    from src.db_pg import get_engine
    from src.repositories import agent_tasks_pg as store

    service.set_policy(owner_user_id="owner1", actor_user_id="owner1", agent_ref=None, agent_id=world.owner_agent)
    headers = {"Authorization": f"Bearer {world.app['analyst_token']}"}
    topic = world.app["client"].post(
        f"/api/v1/agents/{world.asker_agent}/topics", json={"title": "Offsite"}, headers=headers
    )
    topic_id = topic.json()["session_id"]
    asked = service.ask(
        session_id=topic_id,
        caller_user_id=ASKER_ID,
        colleague_email="owner@test.com",
        question="Can Owner join the offsite?",
        why="seating plan",
    )
    with get_engine().begin() as conn:
        task = store.create_on(
            conn,
            task_id="task_refused_wait",
            agent_id=world.asker_agent,
            owner_user_id=ASKER_ID,
            subject_id="offsite:1",
            subject_label="Offsite",
            topic_session_id=topic_id,
            origin_prompt="Plan the offsite.",
            state="queued",
            now=datetime.now(UTC),
        )
    assert commands.dispatch_task(task) == "dispatched"
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agent_runs SET session_id = :s, status = 'running', cancel_requested_at = now() WHERE id = "
                "(SELECT run_id FROM agent_task_runs WHERE task_id = 'task_refused_wait')"
            ),
            {"s": topic_id},
        )

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_channel_threads SET member_session_user_id = 'owner1' WHERE id = :t"),
            {"t": asked["thread_id"]},
        )
    with pytest.raises(TaskRefusal) as private:
        service.thread_wait(
            session_id=topic_id, caller_user_id=ASKER_ID, thread_id=asked["thread_id"], until="2d", note="Waiting."
        )
    assert (private.value.status, private.value.code) == (404, "thread_not_found")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_channel_threads SET member_session_user_id = NULL WHERE id = :t"),
            {"t": asked["thread_id"]},
        )

    with pytest.raises(TaskRefusal) as refused:
        service.thread_wait(
            session_id=topic_id, caller_user_id=ASKER_ID, thread_id=asked["thread_id"], until="2d", note="Waiting."
        )

    assert refused.value.code == "task_run_cancelling"
    with get_engine().connect() as conn:
        open_watches = conn.execute(
            sa.text(
                "SELECT count(*) FROM agent_thread_watches WHERE task_id = 'task_refused_wait' AND fired_at IS NULL"
            )
        ).scalar_one()
    assert open_watches == 0


def test_a_failed_handoff_releases_the_task_it_bound_for_the_unattended_run(world):
    from src.agent_handoffs import service as handoffs
    from src.db_pg import get_engine
    from src.repositories import agent_runs_repo, agents_repo, chat_session_repo, users_repo

    helper = str(uuid.uuid4())
    agents_repo().create(id=helper, owner_user_id=ASKER_ID, name="Helper", slug="helper", status="ready")
    session = chat_session_repo().create_session(
        user_email=users_repo().get_by_id(ASKER_ID)["email"], surface=Surface.API, agent_id=world.asker_agent
    )
    run_id = f"run_{uuid.uuid4().hex[:16]}"
    agent_runs_repo().open_run(
        run_id, world.asker_agent, ASKER_ID, "schedule", "Weekly report.", status="running", session_id=session.id
    )

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION agent_handoffs_refuse() RETURNS trigger AS "
                "$$ BEGIN RAISE EXCEPTION 'handoff refused'; END $$ LANGUAGE plpgsql"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER agent_handoffs_refuse BEFORE INSERT ON agent_handoffs "
                "FOR EACH ROW EXECUTE FUNCTION agent_handoffs_refuse()"
            )
        )
    try:
        with pytest.raises(sa.exc.DBAPIError):
            handoffs.hand_off(
                session_id=session.id, caller_user_id=ASKER_ID, agent_ref="helper", goal="Draft the report."
            )
    finally:
        with get_engine().begin() as conn:
            conn.execute(sa.text("DROP TRIGGER agent_handoffs_refuse ON agent_handoffs"))
            conn.execute(sa.text("DROP FUNCTION agent_handoffs_refuse()"))

    with get_engine().connect() as conn:
        bound = conn.execute(
            sa.text("SELECT count(*) FROM agent_task_runs WHERE run_id = :r"), {"r": run_id}
        ).scalar_one()
        waiting = conn.execute(
            sa.text(
                "SELECT t.state, s.thread_closed_at IS NOT NULL FROM agent_tasks t "
                "JOIN chat_sessions s ON s.id = t.topic_session_id "
                "WHERE t.agent_id = :a AND t.subject_id LIKE 'handoff-wait:%'"
            ),
            {"a": world.asker_agent},
        ).all()
    assert bound == 0
    assert [tuple(w) for w in waiting] == [("cancelled", True)]
