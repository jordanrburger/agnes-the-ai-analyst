from __future__ import annotations

import contextlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

OWNER = "analyst@test.com"
OWNER_ID = "analyst1"
CSM = "other@test.com"
CSM_ID = "other1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("agent questions are Postgres-only")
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
        name: True
        for name in ("autonomous_agent", "agent_conversations", "agent_topics", "agent_job_durable_runs", "people")
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    from app.chat.persistence import ChatRepository

    seeded_app_both["client"].app.state.chat_repo = ChatRepository(None)
    users_repo().create(id=CSM_ID, email=CSM, name="Cora CSM")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (OWNER_ID, CSM_ID):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=OWNER_ID, name="Briefing", slug="briefing", status="ready")
    resource_grants_repo().create(everyone["id"], "agent", agent_id, assigned_by="test")
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM user_group_members WHERE user_id = 'stranger1'"))
    return SimpleNamespace(
        everyone_group=everyone["id"],
        client=seeded_app_both["client"],
        flags=flags,
        engine=get_engine(),
        runs=agent_runs_repo(),
        agent_id=agent_id,
        owner=_auth(seeded_app_both["analyst_token"]),
        admin=_auth(seeded_app_both["admin_token"]),
        csm=_auth(create_access_token(CSM_ID, CSM)),
        stranger=_auth(create_access_token("stranger1", "stranger@test.com")),
        sandbox=_auth(create_access_token(CSM_ID, CSM, extra_claims={"scope": "chat", "chat_session_id": "sess-none"})),
    )


def _open_run(world):
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    world.runs.open_run(
        id=run_id,
        agent_id=world.agent_id,
        owner_user_id=OWNER_ID,
        trigger_kind="schedule",
        prompt="Look at every customer and keep a task for each.",
    )
    return run_id


def _hold(world, subject="customer:1", label="Acme"):
    from src.agent_tasks.commands import continue_task

    run_id = _open_run(world)
    task = continue_task(run_id=run_id, caller_user_id=OWNER_ID, subject_id=subject, label=label)
    assert task["bound"] is True
    return run_id, task


def _ask(run_id, email=CSM, question="Is Acme still on the Pro plan?", tried="The CRM and the billing export"):
    from src.agent_tasks.questions import ask_contact

    return ask_contact(run_id=run_id, caller_user_id=OWNER_ID, contact_email=email, question=question, tried=tried)


def _add_contact(world, email=CSM):
    return world.client.put(
        f"/api/v1/agents/{world.agent_id}/contacts/{email}", json={"consent": True}, headers=world.owner
    )


def _answer(world, question_id, text="Yes, Pro.", headers=None):
    return world.client.post(
        f"/api/v1/agent-questions/{question_id}/answer", json={"text": text}, headers=headers or world.csm
    )


def _scalar(world, sql, **params):
    with world.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar_one()


def _run(world, sql, **params):
    with world.engine.begin() as conn:
        conn.execute(sa.text(sql), params)


def _task_state(world, task_id):
    return _scalar(world, "SELECT state FROM agent_tasks WHERE id = :i", i=task_id)


def _question_state(world, question_id):
    return _scalar(world, "SELECT state FROM agent_questions WHERE id = :i", i=question_id)


def _asked(world, subject="customer:1", label="Acme"):
    run_id, task = _hold(world, subject, label)
    assert _add_contact(world).status_code == 200
    result = _ask(run_id)
    return run_id, task, result["question_id"]


def test_an_agent_asks_a_contact_and_the_answer_resumes_the_task(world):
    run_id, task = _hold(world)
    assert _add_contact(world).json()["created"] is True
    listed = world.client.get(f"/api/v1/agents/{world.agent_id}/contacts", headers=world.owner).json()["data"]
    assert [c["email"] for c in listed] == [CSM]

    asked = _ask(run_id)
    question_id = asked["question_id"]
    assert asked["task_state"] == "waiting_for_answer" and asked["replayed"] is False
    assert _ask(run_id)["question_id"] == question_id
    assert _task_state(world, task["task_id"]) == "waiting_for_answer"
    assert _scalar(world, "SELECT yield_kind FROM agent_task_runs WHERE run_id = :r", r=run_id) == "ask"

    card_id = _scalar(world, "SELECT addressee_message_id FROM agent_questions WHERE id = :i", i=question_id)
    owner_copy = _scalar(world, "SELECT owner_message_id FROM agent_questions WHERE id = :i", i=question_id)
    card_session = _scalar(world, "SELECT session_id FROM chat_messages WHERE id = :i", i=card_id)
    assert _scalar(world, "SELECT user_email FROM chat_sessions WHERE id = :i", i=card_session) == CSM
    assert _scalar(world, "SELECT session_id FROM chat_messages WHERE id = :i", i=owner_copy) == task["topic_id"]
    assert (
        _scalar(world, "SELECT count(*) FROM notifications WHERE user_id = :u AND kind = 'agent_question'", u=CSM_ID)
        == 1
    )
    history = world.client.get(f"/api/chat/sessions/{card_session}/messages", headers=world.csm).json()
    card = next(m for m in history if m["id"] == card_id)
    assert card["agent_question"]["question_id"] == question_id and card["agent_question"]["state"] == "open"

    accepted = _answer(world, question_id)
    assert accepted.status_code == 200 and accepted.json() == {"status": "accepted", "reason": None}
    assert _task_state(world, task["task_id"]) == "queued"
    assert _question_state(world, question_id) == "answered"
    assert _answer(world, question_id, "No, Free.").json()["status"] == "ignored"
    assert _scalar(world, "SELECT answer_text FROM agent_questions WHERE id = :i", i=question_id) == "Yes, Pro."


def test_asking_is_refused_without_a_task_a_contact_or_an_account_that_can_run_the_agent(world):
    from src.agent_tasks.commands import TaskRefusal

    bare_run = _open_run(world)
    with pytest.raises(TaskRefusal) as no_task:
        _ask(bare_run)
    assert no_task.value.code == "ask_requires_task"

    run_id, _task = _hold(world)
    with pytest.raises(TaskRefusal) as not_listed:
        _ask(run_id)
    assert not_listed.value.code == "contact_not_allowed"

    assert _add_contact(world).status_code == 200
    with pytest.raises(TaskRefusal) as no_context:
        _ask(run_id, tried="  ")
    assert no_context.value.code == "tried_required"

    _run(world, "DELETE FROM user_group_members WHERE user_id = :u", u=CSM_ID)
    with pytest.raises(TaskRefusal) as cannot_run:
        _ask(run_id)
    assert cannot_run.value.code == "contact_not_allowed"


def test_contacts_are_managed_by_the_owner_with_consent_for_a_person_who_can_run_the_agent(world):
    url = f"/api/v1/agents/{world.agent_id}/contacts"
    assert world.client.put(f"{url}/{CSM}", json={"consent": False}, headers=world.owner).status_code == 422
    assert world.client.put(f"{url}/{CSM}", json={}, headers=world.owner).json()["detail"]["code"] == "consent_required"
    owner_self = world.client.put(f"{url}/{OWNER}", json={"consent": True}, headers=world.owner)
    assert owner_self.json()["detail"]["code"] == "contact_is_owner"
    outsider = world.client.put(f"{url}/stranger@test.com", json={"consent": True}, headers=world.owner)
    assert outsider.status_code == 409 and outsider.json()["detail"]["code"] == "contact_cannot_run_agent"

    assert world.client.put(f"{url}/{CSM}", json={"consent": True}, headers=world.csm).status_code == 404
    assert world.client.put(f"{url}/{CSM}", json={"consent": True}, headers=world.sandbox).status_code == 403
    assert _add_contact(world).status_code == 200
    assert _add_contact(world).json()["created"] is False
    assert world.client.get(url, headers=world.csm).status_code == 404

    assert world.client.delete(f"{url}/{CSM}", headers=world.owner).status_code == 204
    assert world.client.delete(f"{url}/{CSM}", headers=world.owner).status_code == 404


def test_only_the_addressee_can_answer_and_never_with_an_agent_or_sandbox_credential(world):
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    _run_id, task, question_id = _asked(world)
    session = chat_session_repo().create_session(
        user_email=CSM, surface=Surface.API, agent_id=world.agent_id, session_id=f"s-{uuid.uuid4().hex[:8]}"
    )
    agent_credential = _auth(mint_agent_session_jwt(session.id))

    for headers in (world.owner, world.stranger, world.admin):
        assert _answer(world, question_id, headers=headers).status_code == 404
    assert _answer(world, question_id, headers=world.sandbox).status_code == 403
    assert _answer(world, question_id, headers=agent_credential).status_code in (401, 403)
    assert _question_state(world, question_id) == "open"
    assert _task_state(world, task["task_id"]) == "waiting_for_answer"
    assert _answer(world, "q_missing").status_code == 404
    assert _answer(world, question_id, text=" ").status_code == 422
    assert _answer(world, question_id).json()["status"] == "accepted"


def test_a_late_answer_is_kept_for_the_owner_and_never_reopens_the_task(world):
    from src.agent_tasks.commands import sweep

    _run_id, task, question_id = _asked(world)
    _run(world, "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    sweep()
    assert _question_state(world, question_id) == "expired"
    queued_at = _scalar(world, "SELECT updated_at FROM agent_tasks WHERE id = :i", i=task["task_id"])

    late = _answer(world, question_id, "Sorry, it was Pro.")
    assert late.json()["status"] == "late"
    assert _question_state(world, question_id) == "expired"
    assert _task_state(world, task["task_id"]) == "queued"
    assert _scalar(world, "SELECT updated_at FROM agent_tasks WHERE id = :i", i=task["task_id"]) == queued_at
    assert _scalar(world, "SELECT late_answer_text FROM agent_questions WHERE id = :i", i=question_id) == (
        "Sorry, it was Pro."
    )
    assert (
        _scalar(
            world,
            "SELECT count(*) FROM chat_messages WHERE session_id = :s AND client_msg_id LIKE 'agent_post:question_late_answer:%'",
            s=task["topic_id"],
        )
        == 1
    )
    assert _answer(world, question_id, "Again").json() == {"status": "ignored", "reason": "already_answered"}


def test_a_late_answer_is_not_lost_when_the_owner_has_closed_the_topic(world):
    from src.agent_tasks.commands import sweep
    from src.repositories import agent_conversation_repo

    _run_id, task, question_id = _asked(world)
    _run(world, "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    sweep()
    agent_conversation_repo().close_topic(task["topic_id"], turn_in_flight=lambda: False)

    assert _answer(world, question_id, "Late and the topic is closed").json()["status"] == "late"
    assert _scalar(world, "SELECT late_answer_text FROM agent_questions WHERE id = :i", i=question_id)
    notice = _scalar(
        world,
        "SELECT body FROM notifications WHERE user_id = :u AND kind = 'agent_question_late_answer'",
        u=OWNER_ID,
    )
    assert "Late and the topic is closed" in notice


def test_the_reminder_fires_once_and_expiry_escalates_and_lets_the_task_continue(world):
    from src.agent_tasks.commands import continue_task, sweep

    _run_id, task, question_id = _asked(world)
    _run(world, "UPDATE agent_questions SET remind_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    assert sweep().get("question_reminded") == 1
    assert "question_reminded" not in sweep()
    assert _scalar(world, "SELECT count(*) FROM notifications WHERE event_key = :k", k=f"reminder:{question_id}") == 1

    _run(world, "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    assert sweep().get("question_expired") == 1
    assert _question_state(world, question_id) == "expired"
    assert _task_state(world, task["task_id"]) == "queued"
    assert (
        _scalar(
            world,
            "SELECT count(*) FROM notifications WHERE user_id = :u AND kind = 'agent_question_expired'",
            u=OWNER_ID,
        )
        == 1
    )
    next_run = _open_run(world)
    view = continue_task(run_id=next_run, caller_user_id=OWNER_ID, subject_id="customer:1", label="Acme")
    assert view["bound"] is True and view["question"]["state"] == "expired" and view["question"]["answer"] is None


def test_with_the_switch_off_a_question_still_expires_but_is_not_reminded(world):
    from src.agent_tasks.commands import sweep

    _run_id, task, question_id = _asked(world)
    world.flags["autonomous_agent"] = False
    _run(world, "UPDATE agent_questions SET remind_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    assert "question_reminded" not in sweep()
    assert _scalar(world, "SELECT reminded_at IS NULL FROM agent_questions WHERE id = :i", i=question_id) is True

    _run(world, "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE id = :i", i=question_id)
    assert sweep().get("question_expired") == 1
    assert _question_state(world, question_id) == "expired"
    assert _task_state(world, task["task_id"]) == "queued"
    assert sweep().get("dispatched") is None
    assert _task_state(world, task["task_id"]) == "queued"


def test_a_pause_stops_the_question_clocks_and_an_answer_during_it_is_used_after_resume(world):
    from src.agent_tasks.commands import sweep
    from src.repositories import agent_pauses_repo, agent_tasks_repo

    run_id, task, question_id = _asked(world)
    agent_pauses_repo().pause(world.agent_id, OWNER_ID)
    _run(
        world,
        "UPDATE agent_questions SET remind_at = now() - interval '2 days', expires_at = now() - interval '1 minute' "
        "WHERE id = :i",
        i=question_id,
    )
    assert not any(name.startswith("question_") for name in sweep())
    assert _question_state(world, question_id) == "open"

    assert _answer(world, question_id).json()["status"] == "accepted"
    assert _task_state(world, task["task_id"]) == "queued"
    _run(world, "UPDATE agent_runs SET status = 'succeeded', finished_at = now() WHERE id = :r", r=run_id)

    def due():
        return [t["id"] for t in agent_tasks_repo().dispatch_candidates(50, now=datetime.now(UTC))]

    assert task["task_id"] not in due()
    agent_pauses_repo().resume(world.agent_id)
    assert task["task_id"] in due()


def test_resuming_keeps_the_working_time_that_was_left_across_a_weekend(world):
    from src.repositories.agent_questions_pg import shift_deadlines_on

    _run_id, _task, question_id = _asked(world)
    friday_pause = datetime(2026, 10, 16, 16, 0, tzinfo=UTC)
    monday_deadline = datetime(2026, 10, 19, 10, 0, tzinfo=UTC)
    tuesday_resume = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
    _run(
        world,
        "UPDATE agent_questions SET timezone = 'UTC', remind_at = :d, expires_at = :d, handover_at = :d WHERE id = :i",
        d=monday_deadline,
        i=question_id,
    )
    with world.engine.begin() as conn:
        shift_deadlines_on(conn, world.agent_id, paused_at=friday_pause, now=tuesday_resume)

    assert _scalar(world, "SELECT expires_at FROM agent_questions WHERE id = :i", i=question_id) == datetime(
        2026, 10, 21, 3, 0, tzinfo=UTC
    )
    assert _scalar(world, "SELECT handover_at > :t FROM agent_questions WHERE id = :i", t=tuesday_resume, i=question_id)


def test_two_answers_racing_resolve_once_and_an_answer_racing_expiry_agrees_with_the_stored_state(world):
    from src.agent_tasks.questions import answer_question, expire

    _run_id, _task, question_id = _asked(world)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda text: answer_question(question_id, CSM_ID, text), ["Yes", "No"]))
    assert sorted(o["status"] for o in outcomes) == ["accepted", "ignored"]

    _run_id, _task, racing_id = _asked(world, "customer:2", "Globex")
    _run(world, "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE id = :i", i=racing_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        expiry = pool.submit(expire, racing_id)
        answer = pool.submit(answer_question, racing_id, CSM_ID, "Race")
    final = _question_state(world, racing_id)
    if final == "answered":
        assert answer.result()["status"] == "accepted" and expiry.result() == "stale"
    else:
        assert final == "expired" and expiry.result() == "expired" and answer.result()["status"] == "late"


def test_a_run_that_asked_is_refused_at_the_token_and_cannot_ask_or_deliver_again(world):
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.agent_tasks.commands import TaskRefusal, deliver_result
    from src.repositories import chat_session_repo

    run_id, _task = _hold(world)
    assert _add_contact(world).status_code == 200
    session = chat_session_repo().create_session(
        user_email=OWNER, surface=Surface.API, agent_id=world.agent_id, session_id=f"s-{uuid.uuid4().hex[:8]}"
    )
    _run(world, "UPDATE agent_runs SET session_id = :s WHERE id = :r", s=session.id, r=run_id)
    token = mint_agent_session_jwt(session.id)
    assert resolve_token_to_user(None, token)[1] != "task_yielded"

    _ask(run_id)

    assert resolve_token_to_user(None, token) == (None, "task_yielded")
    with pytest.raises(TaskRefusal) as delivered:
        deliver_result(run_id=run_id, content="Done.\n\n**Sources**\n- CRM")
    assert delivered.value.status == 409

    _run(world, "UPDATE agent_runs SET status = 'succeeded', finished_at = now() WHERE id = :r", r=run_id)
    assert resolve_token_to_user(None, token)[1] != "task_yielded"


def test_a_resumed_run_keeps_every_answer_collected_so_far(world):
    from src.agent_tasks.commands import continue_task

    first_run, task, first_id = _asked(world)
    assert _answer(world, first_id, "Pro plan").json()["status"] == "accepted"
    second_run = _open_run(world)
    resumed = continue_task(run_id=second_run, caller_user_id=OWNER_ID, subject_id="customer:1", label="Acme")
    assert resumed["bound"] is True and resumed["question"]["answer"] == "Pro plan"
    second_id = _ask(second_run, question="Who signed?")["question_id"]
    assert _answer(world, second_id, "The CFO").json()["status"] == "accepted"

    third_run = _open_run(world)
    view = continue_task(run_id=third_run, caller_user_id=OWNER_ID, subject_id="customer:1", label="Acme")
    assert view["question"]["answer"] == "The CFO"
    assert [q["answer"] for q in view["earlier_questions"]] == ["Pro plan"]
    assert first_run != second_run and task["task_id"] == view["task_id"]


def test_cancelling_the_task_withdraws_its_open_question(world):
    from src.agent_tasks.commands import cancel_task

    _run_id, task, question_id = _asked(world)
    cancel_task(task["task_id"], OWNER_ID)

    assert _question_state(world, question_id) == "cancelled"
    assert _answer(world, question_id).json() == {"status": "ignored", "reason": "question_cancelled"}
    assert (
        _scalar(
            world,
            "SELECT resolved_at IS NOT NULL FROM notifications WHERE user_id = :u AND event_key = :k",
            u=CSM_ID,
            k=f"question:{question_id}",
        )
        is True
    )


def test_cli_contacts_and_answering(world, cli_client_both, monkeypatch):
    from src.repositories import agents_repo, resource_grants_repo

    invoke = cli_client_both["invoke"]
    admin_agent = str(uuid.uuid4())
    agents_repo().create(id=admin_agent, owner_user_id="admin1", name="Mine", slug="mine", status="ready")
    resource_grants_repo().create(world.everyone_group, "agent", admin_agent, assigned_by="test")
    monkeypatch.setattr(
        "cli.commands.agent._list_accessible_agents",
        lambda: [{"id": admin_agent, "slug": "mine", "mine": True, "name": "Mine"}],
    )

    added = invoke(["agent", "contact", "add", "mine", CSM, "--yes"])
    assert added.exit_code == 0, added.output
    assert CSM in invoke(["agent", "contact", "list", "mine"]).output
    removed = invoke(["agent", "contact", "remove", "mine", CSM])
    assert removed.exit_code == 0, removed.output
    assert "No contacts" in invoke(["agent", "contact", "list", "mine"]).output

    assert invoke(["agent", "question", "answer", "q_missing", "Yes"]).exit_code == 1


def test_the_questions_of_a_task_are_capped(world, monkeypatch):
    from src.agent_tasks import settings
    from src.agent_tasks.commands import TaskRefusal, continue_task, sweep

    monkeypatch.setattr(settings, "max_questions_per_task", lambda: 1)
    run_id, task = _hold(world)
    assert _add_contact(world).status_code == 200
    _ask(run_id)
    _run(
        world,
        "UPDATE agent_questions SET expires_at = now() - interval '1 minute' WHERE task_id = :t",
        t=task["task_id"],
    )
    sweep()
    next_run = _open_run(world)
    assert continue_task(run_id=next_run, caller_user_id=OWNER_ID, subject_id="customer:1", label="Acme")["bound"]
    with pytest.raises(TaskRefusal) as capped:
        _ask(next_run)
    assert capped.value.code == "question_limit_reached"


def _close_with_engine_error(world, run_id, code="engine_error"):
    from app.chat.agent_run_close import close_agent_run_for_job
    from app.worker.kinds import TURN_FAILED_ERROR_PREFIX

    job_id = f"job_{uuid.uuid4().hex[:12]}"
    _run(world, "UPDATE agent_runs SET job_id = :j, status = 'running' WHERE id = :r", j=job_id, r=run_id)
    error = TURN_FAILED_ERROR_PREFIX + json.dumps({"code": code, "message": "engine failed", "usage": {}})
    close_agent_run_for_job({"id": job_id, "kind": "agent_response", "payload_json": {}}, "failed", error=error)
    return world.runs.get(run_id)


def _engine_end_reasons(world, run_id):
    from src.agent_runs import end_reason

    session_id = f"sess_{run_id}"
    detail = {"engine": "copilot", "final": True, "terminal_observed": True, "is_error": True}
    _run(
        world,
        "UPDATE agent_runs SET session_id = :s, end_detail = CAST(:d AS JSON) WHERE id = :r",
        s=session_id,
        d=json.dumps({**detail, "terminal_reason": "aborted_streaming"}),
        r=run_id,
    )
    return end_reason(world.runs.get(run_id)), end_reason(world.runs.latest_run_ends([session_id])[session_id])


def test_a_run_yielded_on_a_question_is_not_recorded_as_failed(world):
    run_id, task = _hold(world)
    assert _add_contact(world).status_code == 200
    _ask(run_id)

    row = _close_with_engine_error(world, run_id)

    assert row["status"] == "succeeded"
    assert row["report_kind"] == "question"
    assert row["error_code"] is None
    assert _task_state(world, task["task_id"]) == "waiting_for_answer"
    assert _engine_end_reasons(world, run_id) == ("waiting_for_input", "waiting_for_input")


def test_a_yielded_run_closed_by_recovery_is_a_question_and_keeps_earlier_failures(world):
    earlier = f"run_{uuid.uuid4().hex[:12]}"
    world.runs.open_run(
        id=earlier,
        agent_id=world.agent_id,
        owner_user_id=OWNER_ID,
        trigger_kind="schedule",
        trigger_ref="sched-1",
        prompt="p",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    world.runs.close_run(earlier, "failed", error_code="engine_error")
    run_id, _task = _hold(world)
    _run(world, "UPDATE agent_runs SET trigger_ref = 'sched-1' WHERE id = :r", r=run_id)
    assert _add_contact(world).status_code == 200
    _ask(run_id)

    world.runs.close_run(run_id, "failed", error_code="job_failed", error_message="engine_error: gone")

    row = world.runs.get(run_id)
    assert row["status"] == "succeeded" and row["report_kind"] == "question" and row["error_code"] is None
    assert world.runs.get(earlier)["acknowledged_at"] is None


def test_a_failure_unrelated_to_the_yield_stays_failed_and_a_question_is_never_the_clearing_success(world):
    base = datetime(2026, 1, 1, tzinfo=UTC)
    failed = f"run_{uuid.uuid4().hex[:12]}"
    world.runs.open_run(
        id=failed,
        agent_id=world.agent_id,
        owner_user_id=OWNER_ID,
        trigger_kind="schedule",
        trigger_ref="sched-2",
        prompt="p",
        started_at=base,
    )
    world.runs.close_run(failed, "failed", error_code="engine_error")
    run_id, _task = _hold(world)
    _run(world, "UPDATE agent_runs SET trigger_ref = 'sched-2' WHERE id = :r", r=run_id)
    assert _add_contact(world).status_code == 200
    _ask(run_id)

    world.runs.close_run(run_id, "failed", error_code="schema_validation_failed", error_message="bad shape")
    assert world.runs.get(run_id)["status"] == "failed"
    assert world.runs.get(run_id)["error_code"] == "schema_validation_failed"

    other, _ = _hold(world, "customer:2", "Beta")
    _run(world, "UPDATE agent_runs SET trigger_ref = 'sched-2' WHERE id = :r", r=other)
    assert _add_contact(world).status_code == 200
    _ask(other)
    world.runs.close_run(other, "failed", error_code="engine_error")
    assert world.runs.get(other)["report_kind"] == "question"
    assert world.runs.next_success_id("sched-2", base) is None


def test_a_run_that_delivered_its_result_is_not_recorded_as_failed(world):
    from src.agent_tasks.commands import deliver_result

    run_id, task = _hold(world)
    deliver_result(run_id=run_id, content="Done.\n\n**Sources**\n- CRM")

    row = _close_with_engine_error(world, run_id)

    assert row["status"] == "succeeded"
    assert row["report_kind"] == "findings"
    assert row["error_code"] is None
    assert _task_state(world, task["task_id"]) == "done"
    assert _engine_end_reasons(world, run_id) == ("completed", "completed")


@pytest.mark.parametrize("code", ["engine_error", "task_yielded"])
def test_a_run_that_yielded_to_wait_is_not_recorded_as_failed_and_reads_as_waiting(world, code):
    from src.agent_runs import TASK_STILL_WAITING, end_reason
    from src.agent_tasks.commands import wait_task
    from src.repositories import agent_tasks_repo

    run_id, task = _hold(world)
    wait_task(run_id=run_id, caller_user_id=OWNER_ID, until="2h", note="Waiting for Finance Desk")

    row = _close_with_engine_error(world, run_id, code)

    assert row["status"] == "succeeded"
    assert row["error_code"] is None
    assert row["report_kind"] == "none"
    assert end_reason(row) == "task_waiting"
    assert _task_state(world, task["task_id"]) == "queued"
    tasks = agent_tasks_repo()
    assert tasks.still_waiting_runs([run_id]) == {run_id}
    assert world.runs.count_succeeded_since(datetime(2026, 1, 1, tzinfo=UTC)) == 0

    _run(
        world,
        "UPDATE agent_tasks SET state = 'running', dispatch_generation = dispatch_generation + 1 WHERE id = :t",
        t=task["task_id"],
    )

    assert tasks.still_waiting_runs([run_id]) == set()
    assert end_reason({**row, TASK_STILL_WAITING: False}) == "task_waited"


def test_a_run_that_did_not_yield_still_fails_on_an_engine_error(world):
    run_id, _task = _hold(world)

    row = _close_with_engine_error(world, run_id)

    assert row["status"] == "failed"
    assert row["error_code"] == "engine_error"
    assert row["report_kind"] == "problem"
    assert _engine_end_reasons(world, run_id) == ("error", "error")


BOSS = "boss@test.com"
BOSS_ID = "boss1"


def _owner_question(world):
    from datetime import timedelta

    from src.repositories import agent_questions_repo, users_repo

    users_repo().create(id=BOSS_ID, email=BOSS, name="Bea Boss")
    imported = world.client.put(
        "/api/admin/directory/sources/hr",
        json={
            "generated_at": "2026-11-07T08:00:00Z",
            "rows": [
                {"email": BOSS, "unit_path": ["Finance"], "title": "CFO"},
                {"email": OWNER, "unit_path": ["Finance"], "manager_email": BOSS, "title": "Controller"},
            ],
        },
        headers=world.admin,
    )
    assert imported.status_code == 200, imported.text
    now = datetime.now(UTC)
    repo = agent_questions_repo()
    repo.set_backup(world.agent_id, CSM_ID, added_by_user_id=OWNER_ID, now=now)
    run_id, task = _hold(world)
    question_id = _ask(run_id, email=OWNER)["question_id"]
    return question_id, timedelta


def _make_due(world, question_id):
    _run(world, "UPDATE agent_questions SET handover_at = now() - interval '1 minute' WHERE id = :i", i=question_id)


def test_the_subject_of_a_handover_is_never_a_hidden_manager(world):
    from src.agent_tasks.handover import _manager_of
    from src.repositories import users_repo

    top, top_id = "top@test.com", "top1"
    users_repo().create(id=BOSS_ID, email=BOSS, name="Bea Boss")
    users_repo().create(id=top_id, email=top, name="Tom Top")
    imported = world.client.put(
        "/api/admin/directory/sources/hr",
        json={
            "generated_at": "2026-11-07T08:00:00Z",
            "rows": [
                {"email": top, "unit_path": ["Finance"], "title": "CEO"},
                {"email": BOSS, "unit_path": ["Finance"], "manager_email": top, "title": "CFO"},
                {"email": OWNER, "unit_path": ["Finance"], "manager_email": BOSS, "title": "Controller"},
            ],
        },
        headers=world.admin,
    )
    assert imported.status_code == 200, imported.text

    found = _manager_of(OWNER, {OWNER_ID}, {BOSS: BOSS_ID})
    assert found is not None
    account, subject = found
    assert account["email"] == top
    assert subject == OWNER


def test_a_question_to_a_contact_has_no_handover(world):
    _run_id, _task, question_id = _asked(world)
    assert _scalar(world, "SELECT handover_at IS NULL FROM agent_questions WHERE id = :i", i=question_id)
    assert _scalar(world, "SELECT count(*) FROM agent_question_hops WHERE question_id = :i", i=question_id) == 0


def test_an_unanswered_owner_question_goes_to_the_backup_then_the_manager_and_the_first_answer_wins(world):
    from app.auth.jwt import create_access_token
    from src.agent_tasks.commands import sweep

    question_id, _ = _owner_question(world)
    assert _scalar(world, "SELECT count(*) FROM agent_contacts WHERE user_id = :u", u=OWNER_ID) == 0
    assert _scalar(world, "SELECT count(*) FROM agent_question_hops WHERE question_id = :i", i=question_id) == 1
    assert _scalar(world, "SELECT handover_at IS NOT NULL FROM agent_questions WHERE id = :i", i=question_id)

    _make_due(world, question_id)
    assert sweep().get("question_handed") == 1
    assert _scalar(world, "SELECT addressee_user_id FROM agent_questions WHERE id = :i", i=question_id) == CSM_ID
    body = _scalar(
        world,
        "SELECT body FROM notifications WHERE user_id = :u AND kind = 'agent_question' AND target_id = :i",
        u=CSM_ID,
        i=question_id,
    )
    assert "backup for Briefing" in body and "did not answer for 4 working hours" in body
    card_id = _scalar(
        world, "SELECT card_message_id FROM agent_question_hops WHERE question_id = :i AND seq = 1", i=question_id
    )
    card_session = _scalar(world, "SELECT session_id FROM chat_messages WHERE id = :i", i=card_id)
    assert _scalar(world, "SELECT user_email FROM chat_sessions WHERE id = :i", i=card_session) == CSM
    history = world.client.get(f"/api/chat/sessions/{card_session}/messages", headers=world.csm).json()
    shown = next(m for m in history if m["id"] == card_id)["agent_question"]
    assert shown["question_id"] == question_id and "backup" in shown["why"]

    _make_due(world, question_id)
    assert sweep().get("question_handed") == 1
    assert _scalar(world, "SELECT addressee_user_id FROM agent_questions WHERE id = :i", i=question_id) == BOSS_ID
    assert (
        _scalar(world, "SELECT role FROM agent_question_hops WHERE question_id = :i AND seq = 2", i=question_id)
        == "manager"
    )
    assert (
        _scalar(
            world, "SELECT count(*) FROM notifications WHERE user_id = :u AND target_id = :i", u=BOSS_ID, i=question_id
        )
        == 1
    )

    _make_due(world, question_id)
    assert "question_end" in sweep()
    assert _scalar(world, "SELECT handover_at IS NULL FROM agent_questions WHERE id = :i", i=question_id)

    boss = _auth(create_access_token(BOSS_ID, BOSS))
    assert _answer(world, question_id, "Pro, per the contract.", headers=boss).json()["status"] == "accepted"
    assert _scalar(world, "SELECT answered_by_user_id FROM agent_questions WHERE id = :i", i=question_id) == BOSS_ID
    assert _answer(world, question_id, "Free.", headers=world.csm).json()["status"] == "ignored"
    assert _answer(world, question_id, "Free.", headers=world.stranger).status_code == 404
    assert (
        _scalar(world, "SELECT count(*) FROM notifications WHERE target_id = :i AND resolved_at IS NULL", i=question_id)
        == 0
    )


def test_with_people_off_a_due_question_stays_with_its_addressee(world):
    from src.agent_tasks.commands import sweep

    owner_question, _ = _owner_question(world)
    world.flags["people"] = False
    _make_due(world, owner_question)
    assert "question_handed" not in sweep()
    assert _scalar(world, "SELECT addressee_user_id FROM agent_questions WHERE id = :i", i=owner_question) == OWNER_ID


def test_a_copilot_failure_after_a_wait_yield_still_fails(world):
    from src.agent_tasks.commands import wait_task

    run_id, _task = _hold(world)
    wait_task(run_id=run_id, caller_user_id=OWNER_ID, until="2h", note="Waiting for Finance Desk")

    row = _close_with_engine_error(world, run_id, "copilot_error")

    assert row["status"] == "failed"
    assert row["error_code"] == "copilot_error"
    assert row["report_kind"] == "problem"


def _facet_verdict(world, run_id):
    from app.worker.kinds_session_facets import with_run_ends
    from src.session_analysis.deterministic import compute_deterministic
    from src.session_analysis.prompt import build_prompt
    from src.session_analysis.reconcile import LlmFacets, reconcile
    from src.session_analysis.record import ConversationRecord, Message

    session_id = f"sess_{run_id}"
    _run(world, "UPDATE agent_runs SET session_id = :s WHERE id = :r", s=session_id, r=run_id)
    dispatch = Message(role="user", content="Look at every customer and keep a task for each.")
    record = ConversationRecord(
        source="chat",
        thread_id=session_id,
        conversation_start=None,
        conversation_end=None,
        transcript=f"user: {dispatch.content}",
        messages=(dispatch,),
        turn_count=1,
        message_count=1,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status="ok",
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=None,
        total_cost=None,
        primary_model=None,
        unattended=True,
    )
    record = with_run_ends([record])[0]
    deterministic = compute_deterministic(record)
    prompt = build_prompt(record, deterministic)
    answered = "\nassistant: " in prompt.split("BEGIN TRANSCRIPT", 1)[1]
    model = LlmFacets(
        task_summary="s",
        task_label="l",
        task_category="other",
        outcome_type="explanation" if answered else "other",
        task_succeeded=answered,
        failure_type="" if answered else "abrupt_termination",
        failure_detail="",
        improvement_suggestion="",
        conversation_completed=answered,
        user_acknowledgment=False,
        follow_up_question=False,
        task_completed=answered,
        user_sentiment="no_reaction",
        task_success_confidence=0.8,
        explicit_feedback="",
    )
    return record, prompt, reconcile(record, deterministic, model)


def test_session_analysis_judges_a_delivered_task_run_by_its_delivered_result(world):
    from src.agent_tasks.commands import deliver_result
    from src.session_analysis.prompt import transcript_for_extraction

    run_id, _task = _hold(world)
    deliver_result(run_id=run_id, content="Acme stays on the Pro plan. " + "Detail. " * 3000 + "Renewal is in March.")
    _close_with_engine_error(world, run_id)

    record, prompt, verdict = _facet_verdict(world, run_id)

    assert record.run_end_reason == "completed"
    assert "delivered its result" in prompt.split("BEGIN TRANSCRIPT", 1)[0]
    for signals, personal in ((False, False), (True, False), (True, True)):
        transcript, _ = transcript_for_extraction(record, knowledge_signals=signals, personal_signals=personal)
        assert "Look at every customer" in transcript and "Renewal is in March." in transcript
    assert (verdict.task_succeeded, verdict.success_signal_source) == (True, "llm_verdict")


def test_session_analysis_reads_a_delivered_result_only_once_its_topic_is_cleared(world, monkeypatch):
    from app import instance_config
    from src.agent_tasks.commands import deliver_result
    from src.repositories import session_classification_repo
    from src.session_sensitivity.events import chat_message_events, chat_messages
    from src.session_sensitivity.policy import SensitivityConfig

    run_id, task = _hold(world)
    deliver_result(run_id=run_id, content="Acme stays on the Pro plan until March.")
    _close_with_engine_error(world, run_id)
    topic = _scalar(world, "SELECT topic_session_id FROM agent_tasks WHERE id = :t", t=task["task_id"])
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())

    def rate(decision):
        events = chat_message_events(chat_messages(topic))
        session_classification_repo().save_rating(
            "chat",
            topic,
            user_id=OWNER_ID,
            provider="p",
            status="ok",
            error=None,
            categories={},
            extras={},
            versions={},
            checked=[(event.key, event.sha256) for event in events],
            checked_chars=0,
            decision=decision,
            last_event_at=None,
            chunks=[],
            content_seen_at=datetime.now(UTC),
        )
        record, prompt, _verdict = _facet_verdict(world, run_id)
        return record.delivery_readiness, record.delivered_result, "Acme stays" in prompt

    assert rate("pending") == ("wait", None, False)
    assert rate("restrict") == ("never", None, False)
    assert rate("normal") == ("ready", "Acme stays on the Pro plan until March.", True)


def test_session_analysis_still_fails_a_task_run_that_failed_after_delivering(world):
    from src.agent_tasks.commands import deliver_result

    run_id, _task = _hold(world)
    deliver_result(run_id=run_id, content="Acme stays on the Pro plan until March.")
    world.runs.close_run(run_id, "failed", error_code="schema_validation_failed", error_message="bad shape")

    record, prompt, verdict = _facet_verdict(world, run_id)

    assert record.delivered_result is None
    assert "Acme stays on the Pro plan" not in prompt
    assert (verdict.task_succeeded, verdict.success_signal_source, verdict.failure_type) == (
        False,
        "run_end",
        "technical_error",
    )
