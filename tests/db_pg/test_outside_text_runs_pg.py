from __future__ import annotations

import pytest

from tests.db_pg.test_agent_schedule_proposals_pg import OWNER, _auth, _chat_credential, _live_turn
from tests.db_pg.test_agent_schedule_proposals_pg import world as _world

schedule_world = _world


@pytest.fixture
def world(schedule_world, monkeypatch):
    from src.chief_of_staff.provisioning import SWITCH

    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    schedule_world.flags["agent_chat_setup"] = True
    schedule_world.flags[SWITCH] = True
    return schedule_world


pytestmark = pytest.mark.pg_only

SCHEDULE_BODY = {"schedule": "daily 09:00", "prompt": "Warn me about open invoices."}


def _run_for(world, origin, trigger_kind):
    from src.repositories import agent_runs_repo

    session = _live_turn(world, origin=origin)
    agent_runs_repo().open_run(
        id=f"run-{session.id}",
        agent_id=world.agent_id,
        owner_user_id="owner1",
        prompt="Check invoices",
        session_id=session.id,
        status="running",
        trigger_kind=trigger_kind,
    )
    return session


def _call(world, session, method, path, **kwargs):
    headers = _auth(_chat_credential("owner1", OWNER, session.id))
    return getattr(world.client, method)(path, headers=headers, **kwargs)


@pytest.mark.parametrize(("origin", "trigger"), [("webhook", "webhook"), ("artifact_watch", "webhook")])
def test_a_run_started_by_outside_text_reports_but_changes_nothing_shared(world, origin, trigger):
    session = _run_for(world, origin, trigger)
    refused = _call(world, session, "put", "/api/v1/own-schedules/morning", json=SCHEDULE_BODY)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "outside_text_run"
    assert _call(world, session, "get", "/api/v1/own-schedules").status_code == 200
    assert _call(world, session, "get", "/api/v1/agent-tasks").status_code != 403
    memory = _call(world, session, "post", f"/api/v1/sessions/{session.id}/memories", json={"content": "x"})
    assert memory.status_code == 403
    assert memory.json()["detail"]["code"] == "outside_text_run"


def test_a_scheduled_run_of_the_same_agent_is_not_refused(world):
    session = _run_for(world, "schedule", "schedule")
    refused = _call(world, session, "put", "/api/v1/own-schedules/morning", json=SCHEDULE_BODY)
    assert (refused.json().get("detail") or {}).get("code") != "outside_text_run"


def test_a_task_opened_by_an_outside_text_run_is_dispatched_with_that_origin(world, monkeypatch):
    from app.chat import agent_jobs
    from src.agent_tasks import commands
    from src.repositories import agent_tasks_repo

    session = _run_for(world, "webhook", "webhook")
    opened = _call(
        world, session, "post", "/api/v1/agent-tasks/continue", json={"subject_id": "inv-1", "label": "Invoice 1"}
    )
    assert opened.status_code == 200, opened.text
    task_id = opened.json()["task_id"]
    with agent_tasks_repo().engine.connect() as conn:
        from src.repositories import agent_tasks_pg

        task = agent_tasks_pg.get_on(conn, task_id)
    assert task["outside_origin"] == "webhook"

    sent = {}
    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    monkeypatch.setattr(agent_jobs, "create_job", lambda payload, **kw: sent.update(payload) or {"id": "j"})
    commands.dispatch_task({**task, "state": "queued"})
    assert sent["origin"] == "webhook"


def test_an_outside_text_run_that_binds_an_existing_task_marks_it(world, monkeypatch):
    import sqlalchemy as sa

    from app.chat import agent_jobs
    from src.agent_tasks import commands
    from src.db_pg import get_engine
    from src.repositories import agent_tasks_pg

    clean = _run_for(world, "schedule", "schedule")
    opened = _call(
        world, clean, "post", "/api/v1/agent-tasks/continue", json={"subject_id": "inv-2", "label": "Invoice 2"}
    )
    assert opened.status_code == 200, opened.text
    task_id = opened.json()["task_id"]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agent_tasks SET state = 'queued', next_attempt_at = now() - interval '1 minute' WHERE id = :i"
            ),
            {"i": task_id},
        )
        conn.execute(sa.text("DELETE FROM agent_task_runs WHERE task_id = :i"), {"i": task_id})
        assert agent_tasks_pg.get_on(conn, task_id)["outside_origin"] is None

    hostile = _run_for(world, "webhook", "webhook")
    bound = _call(
        world, hostile, "post", "/api/v1/agent-tasks/continue", json={"subject_id": "inv-2", "label": "Invoice 2"}
    )
    assert bound.status_code == 200 and bound.json()["bound"] is True, bound.text
    with get_engine().begin() as conn:
        task = agent_tasks_pg.get_on(conn, task_id)
    assert task["outside_origin"] == "webhook"

    sent = {}
    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    monkeypatch.setattr(agent_jobs, "create_job", lambda payload, **kw: sent.update(payload) or {"id": "j"})
    commands.dispatch_task({**task, "state": "queued"})
    assert sent["origin"] == "webhook"
