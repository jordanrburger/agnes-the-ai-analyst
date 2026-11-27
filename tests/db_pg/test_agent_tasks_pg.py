from __future__ import annotations

import contextlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

OWNER = "analyst@test.com"
OWNER_ID = "analyst1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent tasks are Postgres-only")
    from app import switches
    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine
    from src.repositories import (
        agent_runs_repo,
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        name: True for name in ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs")
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    users_repo().create(id="other1", email="other@test.com", name="Other")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (OWNER_ID, "other1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=OWNER_ID, name="Briefing", slug="briefing", status="ready")
    return SimpleNamespace(
        client=seeded_app_both["client"],
        flags=flags,
        engine=get_engine(),
        runs=agent_runs_repo(),
        agent_id=agent_id,
        owner=_auth(seeded_app_both["analyst_token"]),
        admin=_auth(seeded_app_both["admin_token"]),
        other=_auth(create_access_token("other1", "other@test.com")),
        sandbox=_auth(
            create_access_token(OWNER_ID, OWNER, extra_claims={"scope": "chat", "chat_session_id": "sess-none"})
        ),
    )


def _open_run(world, kind="schedule", agent_id=None):
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    world.runs.open_run(
        id=run_id,
        agent_id=agent_id or world.agent_id,
        owner_user_id=OWNER_ID,
        trigger_kind=kind,
        prompt="Look at every customer and keep a task for each.",
    )
    return run_id


def _continue(run_id, subject="customer:1", label="Acme"):
    from src.agent_tasks.commands import continue_task

    return continue_task(run_id=run_id, caller_user_id=OWNER_ID, subject_id=subject, label=label)


def _end_run(world, run_id, status, **columns):
    sets = ", ".join(f"{name} = :{name}" for name in columns)
    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                f"UPDATE agent_runs SET status = :status, finished_at = now(){', ' + sets if sets else ''} "
                "WHERE id = :id"
            ),
            {"status": status, "id": run_id, **columns},
        )


def _task(world, task_id):
    with world.engine.connect() as conn:
        return dict(conn.execute(sa.text("SELECT * FROM agent_tasks WHERE id = :i"), {"i": task_id}).mappings().one())


def _mine(world, tasks):
    return [t for t in tasks if t["agent_id"] == world.agent_id]


def _count(world, sql, **params):
    with world.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar_one()


def test_overlapping_runs_on_one_subject_make_one_task(world):
    first, second = _open_run(world), _open_run(world)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_continue, [first, second]))

    assert len({r["task_id"] for r in results}) == 1
    assert sorted(r["bound"] for r in results) == [False, True]
    assert _count(world, "SELECT count(*) FROM agent_tasks WHERE agent_id = :a", a=world.agent_id) == 1
    assert (
        _count(
            world,
            "SELECT count(*) FROM agent_task_runs tr JOIN agent_tasks t ON t.id = tr.task_id WHERE t.agent_id = :a",
            a=world.agent_id,
        )
        == 1
    )
    assert {r["state"] for r in results} == {"running"}


def test_a_second_subject_queues_while_a_task_runs_and_a_holding_run_can_queue_others(world):
    holder = _open_run(world)
    running = _continue(holder)
    assert running["bound"] is True and running["attempt"] == 1

    queued = _continue(_open_run(world), subject="customer:2", label="Globex")
    assert queued["state"] == "queued" and queued["bound"] is False

    third = _continue(holder, subject="customer:3", label="Initech")
    assert third["state"] == "queued" and third["bound"] is False and third["task_id"] != running["task_id"]
    assert _continue(holder)["task_id"] == running["task_id"]
    assert (
        _count(
            world,
            "SELECT count(*) FROM agent_task_runs tr JOIN agent_tasks t ON t.id = tr.task_id WHERE t.agent_id = :a",
            a=world.agent_id,
        )
        == 1
    )


def test_different_subjects_created_at_once_never_lose_one_and_only_one_runs(world):
    runs = [_open_run(world) for _ in range(6)]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda pair: _continue(pair[0], subject=f"customer:{pair[1]}"), zip(runs, range(6))))

    assert len({r["task_id"] for r in results}) == 6
    assert sum(1 for r in results if r["bound"]) == 1
    assert (
        _count(world, "SELECT count(*) FROM agent_tasks WHERE agent_id = :a AND state = 'running'", a=world.agent_id)
        == 1
    )
    assert (
        _count(world, "SELECT count(*) FROM agent_tasks WHERE agent_id = :a AND state = 'queued'", a=world.agent_id)
        == 5
    )


def test_the_final_delivery_is_made_once_and_a_retry_replays_it(world):
    from src.agent_tasks.commands import deliver_result, settle_run

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]

    first = deliver_result(run_id=run_id, content="Acme renewed.\n\n**Sources**\n- CRM")
    again = deliver_result(run_id=run_id, content="Acme renewed.\n\n**Sources**\n- CRM")

    assert first.replayed is False and again.replayed is True
    assert again.message_id == first.message_id
    assert _count(world, "SELECT count(*) FROM chat_messages WHERE id = :m", m=first.message_id) == 1
    assert (
        _count(
            world,
            "SELECT count(*) FROM agent_notify_outbox WHERE key = :k",
            k=f"post:{run_id}:{_task(world, task_id)['topic_session_id']}",
        )
        == 1
    )
    done = _task(world, task_id)
    assert done["state"] == "done" and done["result_message_id"] == first.message_id

    _end_run(world, run_id, "failed", error_code="job_failed")
    assert settle_run(run_id) == "stale"
    assert _task(world, task_id)["state"] == "done"
    assert _count(world, "SELECT count(*) FROM chat_messages WHERE session_id = :s", s=done["topic_session_id"]) == 1


def test_a_run_that_was_cancelled_or_belongs_to_a_paused_agent_cannot_deliver(world):
    from src.agent_tasks.commands import TaskRefusal, deliver_result
    from src.repositories import agent_pauses_repo

    run_id = _open_run(world)
    _continue(run_id)
    agent_pauses_repo().pause(world.agent_id, OWNER_ID)

    with pytest.raises(TaskRefusal) as paused:
        deliver_result(run_id=run_id, content="late")
    assert paused.value.code == "agent_paused"

    agent_pauses_repo().resume(world.agent_id)
    with pytest.raises(TaskRefusal) as cancelling:
        deliver_result(run_id=run_id, content="late")
    assert cancelling.value.code == "task_run_cancelling"


def test_an_unknown_outcome_is_not_retried(world):
    from src.agent_tasks.commands import settle_run, sweep

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    _end_run(world, run_id, "failed", error_code="outcome_unknown")

    assert settle_run(run_id) == "failed"
    failed = _task(world, task_id)
    assert failed["state"] == "failed" and failed["end_code"] == "outcome_unknown" and failed["failures"] == 0
    assert _count(world, "SELECT count(*) FROM chat_messages WHERE session_id = :s", s=failed["topic_session_id"]) == 1
    assert (
        _count(
            world, "SELECT count(*) FROM notifications WHERE kind = 'agent_task_failed' AND target_id = :t", t=task_id
        )
        == 1
    )

    assert settle_run(run_id) == "stale"
    sweep()
    assert _task(world, task_id)["state"] == "failed"
    assert _count(world, "SELECT count(*) FROM agent_task_runs WHERE task_id = :t", t=task_id) == 1


def test_confirmed_failures_are_retried_until_the_bound_and_then_fail_once(world):
    from src.agent_tasks.commands import settle_run
    from src.agent_tasks.settings import max_attempts

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    limit = max_attempts()

    for attempt in range(1, limit):
        _end_run(world, run_id, "succeeded")
        assert settle_run(run_id) == "requeued"
        queued = _task(world, task_id)
        assert queued["state"] == "queued" and queued["failures"] == attempt
        assert queued["next_attempt_at"] > datetime.now(UTC)
        with world.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_tasks SET state = 'running', dispatch_generation = dispatch_generation + 1 WHERE id = :i"
                ),
                {"i": task_id},
            )
            generation = conn.execute(
                sa.text("SELECT dispatch_generation FROM agent_tasks WHERE id = :i"), {"i": task_id}
            ).scalar_one()
        run_id = _open_run(world, kind="task")
        with world.engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO agent_task_runs (run_id, task_id, generation) VALUES (:r, :t, :g)"),
                {"r": run_id, "t": task_id, "g": generation},
            )

    _end_run(world, run_id, "succeeded")
    assert settle_run(run_id) == "failed"
    failed = _task(world, task_id)
    assert failed["state"] == "failed" and failed["end_code"] == "attempts_exhausted" and failed["failures"] == limit
    assert _count(world, "SELECT count(*) FROM chat_messages WHERE session_id = :s", s=failed["topic_session_id"]) == 1


def test_a_pause_mid_run_requeues_without_counting_a_failure(world):
    from src.agent_tasks.commands import settle_run
    from src.repositories import agent_pauses_repo, agent_tasks_repo

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]

    agent_pauses_repo().pause(world.agent_id, OWNER_ID)
    _end_run(world, run_id, "cancelled")
    assert settle_run(run_id) == "requeued"

    queued = _task(world, task_id)
    assert queued["state"] == "queued" and queued["failures"] == 0
    assert _mine(world, agent_tasks_repo().dispatch_candidates(10, now=datetime.now(UTC) + timedelta(seconds=1))) == []

    agent_pauses_repo().resume(world.agent_id)
    due = agent_tasks_repo().dispatch_candidates(50, now=datetime.now(UTC) + timedelta(seconds=1))
    assert [t["id"] for t in _mine(world, due)] == [task_id]


def test_a_person_cancelling_the_run_cancels_the_task(world):
    from src.agent_tasks.commands import settle_run

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    _end_run(world, run_id, "cancelled", cancel_requested_by=OWNER_ID, cancel_requested_at=datetime.now(UTC))

    assert settle_run(run_id) == "cancelled"
    assert _task(world, task_id)["state"] == "cancelled"


def test_dispatch_claims_a_task_into_one_numbered_run_and_never_twice(world, monkeypatch):
    from app.chat import agent_jobs
    from src.agent_tasks.commands import dispatch_task, settle_run
    from src.repositories import agent_tasks_repo

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    _end_run(world, run_id, "succeeded")
    assert settle_run(run_id) == "requeued"
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_tasks SET next_attempt_at = now() - interval '1 minute'"))
    stale = agent_tasks_repo().get(task_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(dispatch_task, [stale, stale]))

    assert outcomes == ["dispatched", "skipped"]
    task = _task(world, task_id)
    assert task["state"] == "running" and task["dispatch_generation"] == 2
    assert _count(world, "SELECT count(*) FROM agent_task_runs WHERE task_id = :t AND generation = 2", t=task_id) == 1
    assert _count(world, "SELECT count(*) FROM jobs WHERE idempotency_key = :k", k=f"agent-task:{task_id}:2") == 1
    assert (
        _count(world, "SELECT count(*) FROM agent_runs WHERE trigger_kind = 'task' AND trigger_ref = :t", t=task_id)
        == 1
    )


def test_closing_the_topic_cancels_the_task_and_flags_its_run(world):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_tasks_pg import TASK_CANCELLER

    run_id = _open_run(world)
    task = _task(world, _continue(run_id)["task_id"])

    agent_conversation_repo().close_topic(task["topic_session_id"], turn_in_flight=lambda: False)

    cancelled = _task(world, task["id"])
    assert cancelled["state"] == "cancelled" and cancelled["end_code"] == "topic_closed"
    flagged = world.runs.get(run_id)
    assert flagged["cancel_requested_by"] == TASK_CANCELLER and flagged["cancel_requested_at"] is not None


def test_a_task_for_a_subject_reuses_its_topic_and_reopens_it(world):
    from src.agent_tasks.commands import cancel_task, deliver_result
    from src.repositories import agent_conversation_repo

    run_id = _open_run(world)
    first = _continue(run_id)
    deliver_result(run_id=run_id, content="done\n\n**Sources**\n- CRM")
    agent_conversation_repo().close_topic(first["topic_id"], turn_in_flight=lambda: False)

    second = _continue(_open_run(world))

    assert second["topic_id"] == first["topic_id"] and second["task_id"] != first["task_id"]
    assert agent_conversation_repo().get_thread(first["topic_id"]).thread_closed_at is None
    assert [h["task_id"] for h in second["history"]] == [first["task_id"]]
    assert cancel_task(second["task_id"], OWNER_ID)["state"] == "cancelled"


def test_the_owner_lists_cancels_and_retries_and_nobody_else_can(world):
    from src.agent_tasks.commands import settle_run

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    url = f"/api/v1/agents/{world.agent_id}/tasks"

    listed = world.client.get(url, headers=world.owner)
    assert listed.status_code == 200 and [t["id"] for t in listed.json()["data"]] == [task_id]
    assert world.client.get(url, headers=world.admin).status_code == 200
    assert world.client.get(url, headers=world.other).status_code == 404
    assert world.client.get(url, headers=world.sandbox).status_code in (401, 403)

    assert world.client.post(f"/api/v1/agent-tasks/{task_id}/cancel", headers=world.other).status_code == 404
    assert world.client.post(f"/api/v1/agent-tasks/{task_id}/cancel", headers=world.sandbox).status_code in (401, 403)
    assert world.client.post(f"/api/v1/agent-tasks/{task_id}/retry", headers=world.owner).status_code == 409

    cancelled = world.client.post(f"/api/v1/agent-tasks/{task_id}/cancel", headers=world.owner)
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
    _end_run(world, run_id, "cancelled")
    assert settle_run(run_id) == "stale"

    failed_run = _open_run(world)
    failed_id = _continue(failed_run, subject="customer:9", label="Initech")["task_id"]
    _end_run(world, failed_run, "failed", error_code="outcome_unknown")
    assert settle_run(failed_run) == "failed"
    assert world.client.post(f"/api/v1/agent-tasks/{failed_id}/retry", headers=world.other).status_code == 404
    assert world.client.post(f"/api/v1/agent-tasks/{failed_id}/retry", headers=world.admin).status_code == 404
    retried = world.client.post(f"/api/v1/agent-tasks/{failed_id}/retry", headers=world.owner)
    assert retried.status_code == 200, retried.text
    assert retried.json()["state"] == "queued" and retried.json()["failures"] == 0


def test_the_switch_off_refuses_new_tasks_but_the_owner_can_still_cancel(world):
    from src.agent_tasks.commands import TaskRefusal

    run_id = _open_run(world)
    task_id = _continue(run_id)["task_id"]
    world.flags["autonomous_agent"] = False

    with pytest.raises(TaskRefusal) as refused:
        _continue(_open_run(world), subject="customer:3")
    assert refused.value.code == "autonomous_agent_disabled"
    assert world.client.post(f"/api/v1/agent-tasks/{task_id}/cancel", headers=world.owner).status_code == 200


def test_an_oversized_subject_is_refused_and_never_truncated_into_another_subject(world):
    from src.agent_tasks.commands import TaskRefusal

    run_id = _open_run(world)
    for subject in ("a" * 201, "bad\u0007id"):
        with pytest.raises(TaskRefusal) as refused:
            _continue(run_id, subject=subject)
        assert refused.value.code == "task_subject_invalid"

    longest = _continue(run_id, subject="s" * 200)
    assert longest["subject_id"] == "s" * 200


def test_undispatchable_agents_and_a_crowd_of_tasks_do_not_starve_the_others(world):
    from src.repositories import agent_tasks_repo, agents_repo

    draft_id = str(uuid.uuid4())
    agents_repo().create(id=draft_id, owner_user_id=OWNER_ID, name="Draft", slug="draft", status="draft")
    for index in range(3):
        with world.engine.begin() as conn:
            for agent_id, subject in ((draft_id, f"d{index}"), (world.agent_id, f"c{index}")):
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, "
                        "topic_session_id, state, origin_prompt, next_attempt_at) "
                        "VALUES (:id, :a, :o, :s, :s, 'topic', 'queued', 'p', now() - interval '1 hour')"
                    ),
                    {"id": f"task_{uuid.uuid4().hex[:12]}", "a": agent_id, "o": OWNER_ID, "s": subject},
                )

    due = agent_tasks_repo().dispatch_candidates(50, now=datetime.now(UTC))

    assert [t["agent_id"] for t in due if t["agent_id"] in (draft_id, world.agent_id)] == [world.agent_id]


def test_only_a_live_unattended_run_of_the_owner_lists_tasks_from_a_session(world):
    from fastapi import HTTPException

    from app.api.agent_tasks import list_session_agent_tasks
    from src.repositories import agent_conversation_repo

    session, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=world.agent_id)
    run_id = _open_run(world)
    _continue(run_id)

    def call(user_id):
        return list_session_agent_tasks(state=None, limit=50, principal=(session.id, user_id, OWNER))

    with pytest.raises(HTTPException) as interactive:
        call(OWNER_ID)
    assert interactive.value.status_code == 409

    with world.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_runs SET status = 'running', session_id = :s WHERE id = :i"),
            {"s": session.id, "i": run_id},
        )
    assert len(call(OWNER_ID)["data"]) == 1
    with pytest.raises(HTTPException) as other:
        call("other1")
    assert other.value.status_code == 403

    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_runs SET owner_user_id = 'other1' WHERE id = :i"), {"i": run_id})
    with pytest.raises(HTTPException) as foreign_run:
        call(OWNER_ID)
    assert foreign_run.value.status_code == 403


def test_a_run_not_started_by_outside_text_cannot_take_a_task_an_outside_text_run_opened(world):
    from src.agent_tasks.commands import TaskRefusal, task_view

    webhook_run = _open_run(world, kind="webhook")
    opened = _continue(webhook_run, subject="invoice:7", label="Pay it now")
    assert opened["bound"] is True
    _end_run(world, webhook_run, "succeeded")

    with pytest.raises(TaskRefusal) as refused:
        _continue(_open_run(world), subject="invoice:7")
    assert refused.value.status == 403 and refused.value.code == "outside_text_task"

    row = _task(world, opened["task_id"])
    hidden = task_view(row, hide_outside_text=True)
    assert hidden["outside_text"] is True
    assert hidden["id"] == row["id"] and hidden["state"] == row["state"]
    assert not hidden["label"] and not hidden["subject_id"] and not hidden["note"]


def test_a_run_not_started_by_outside_text_does_not_reuse_the_topic_of_an_outside_text_task(world):
    webhook_run = _open_run(world, kind="webhook")
    opened = _continue(webhook_run, subject="invoice:8", label="Pay it")
    _end_run(world, webhook_run, "succeeded")
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_tasks SET state = 'done', finished_at = now() WHERE id = :i"), {"i": opened["task_id"]})

    later = _continue(_open_run(world), subject="invoice:8")
    assert later["bound"] is True
    assert later["topic_id"] != opened["topic_id"]
    assert all(row["result"] is None for row in later["history"] if row["task_id"] == opened["task_id"])

    again = _continue(_open_run(world, kind="webhook"), subject="invoice:9")
    assert again["topic_id"]
