from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows import human_tasks
from src.workflows.engine.coordinator import Coordinator
from src.workflows.engine.executors import ExecutorRegistry
from src.workflows.errors import InvalidAnswer, NotEligible, TaskClosed
from src.workflows.locks import lock_root
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _fence,
    _root,
    _save,
    _state,
    _steps,
)
from tests.db_pg.test_workflows_pg import _wait_until_blocked

pytestmark = pytest.mark.pg_only

ASK = """
workflow: human-demo
goal: "A named person answers before the run goes on"
trigger: {manual: true}
bindings:
  checker: {person: wf-other}
do:
  - ask:
      human: $bindings.checker
      task: "Is the plan fine?"
      output_schema: {verdict: [agree, disagree], "note?": string}
"""

PLAIN = ASK.replace('      output_schema: {verdict: [agree, disagree], "note?": string}\n', "")


@pytest.fixture(autouse=True)
def switch(monkeypatch):
    from app import switches

    state = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "agent_workflows" else real(name, *a, **k),
    )
    return state


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


def _registry() -> ExecutorRegistry:
    registry = ExecutorRegistry()
    registry.register_step("human", human_tasks.HumanStepExecutor())
    return registry


def _tick(root: str, **kwargs):
    return Coordinator(fence=_fence(), executors=_registry(), switch=lambda: True, **kwargs).tick(root)


def _task(root: str) -> dict:
    from src.repositories import workflow_human_tasks_repo

    with workflow_human_tasks_repo().engine.connect() as conn:
        rows = (
            conn.execute(sa.text("SELECT * FROM workflow_human_tasks WHERE root_run_id = :r"), {"r": root})
            .mappings()
            .all()
        )
    assert len(rows) == 1
    return dict(rows[0])


def _notices(user_id: str) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    with notifications_inbox_repo().engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text("SELECT * FROM notifications WHERE user_id = :u AND kind = 'workflow_task'"), {"u": user_id}
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


def test_a_person_step_asks_the_named_person_and_the_run_goes_on_after_the_answer(svc):
    _, activation = _save(svc, ASK)
    root = _root(activation)
    assert not _tick(root).done
    task = _task(root)
    assert task["assignee_user_id"] == OTHER and task["state"] == "open"
    assert task["task"] == "Is the plan fine?"
    assert [n["target_id"] for n in _notices(OTHER)] == [task["id"]]
    assert _notices(OWNER) == []

    assert not _tick(root).done
    assert _task(root)["id"] == task["id"] and len(_notices(OTHER)) == 1

    shown = human_tasks.list_pending(OTHER)
    assert [t["id"] for t in shown] == [task["id"]] and shown[0]["step"] == "ask"
    assert human_tasks.list_pending(OWNER) == []

    answered = human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "agree"})
    assert answered["state"] == "answered"
    result = _tick(root)
    assert result.state == "succeeded" and _state(root) == "succeeded"
    assert _steps(root)["ask"]["output"] == {"verdict": "agree"}
    assert human_tasks.list_pending(OTHER) == []
    assert _notices(OTHER)[0]["resolved_at"] is not None


def test_a_step_without_a_declared_answer_takes_one_text(svc):
    _, activation = _save(svc, PLAIN)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    assert human_tasks.list_pending(OTHER)[0]["answer_schema"]["required"] == ["answer"]
    human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"answer": "Go ahead"})
    assert _tick(root).state == "succeeded"
    assert _steps(root)["ask"]["output"] == {"answer": "Go ahead"}


def test_only_the_named_person_answers_and_a_bad_answer_leaves_the_task_open(svc):
    _, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    with pytest.raises(NotEligible):
        human_tasks.answer_task(task_id=task["id"], user_id=OWNER, answer={"verdict": "agree"})
    for bad in ({"verdict": "maybe"}, {}, {"verdict": "agree", "extra": 1}, {"verdict": "agree", "note": float("nan")}):
        with pytest.raises(InvalidAnswer):
            human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer=bad)
    assert _task(root)["state"] == "open"
    human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "disagree"})
    with pytest.raises(TaskClosed):
        human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "agree"})
    assert _task(root)["answer"] == {"verdict": "disagree"}


def test_two_answers_at_once_let_exactly_one_win(svc, pg_engine):
    _, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    outcomes: list[str] = []

    def answer(verdict: str) -> None:
        try:
            human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": verdict})
            outcomes.append("answered")
        except TaskClosed:
            outcomes.append("closed")

    with pg_engine.begin() as holder:
        lock_root(holder, root)
        threads = [threading.Thread(target=answer, args=(v,)) for v in ("agree", "disagree")]
        for thread in threads:
            thread.start()
        _wait_until_blocked(pg_engine, 2)
    for thread in threads:
        thread.join(20)
    assert sorted(outcomes) == ["answered", "closed"]
    assert _task(root)["state"] == "answered"


def test_an_unanswered_task_expires_and_ends_the_step(svc):
    from src.repositories import workflow_human_tasks_repo

    _, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    with workflow_human_tasks_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_human_tasks SET expires_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) - timedelta(minutes=1), "id": task["id"]},
        )
    with pytest.raises(TaskClosed):
        human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "agree"})
    assert human_tasks.list_pending(OTHER) == []
    assert workflow_human_tasks_repo().expire_due(datetime.now(UTC)) == 1
    result = _tick(root)
    assert result.state == "failed" and _task(root)["state"] == "expired"
    assert "expired" in _steps(root)["ask"]["decision"]["error"]
    assert human_tasks.close_stale_notices() == 1
    assert _notices(OTHER)[0]["resolved_at"] is not None


def test_cancelling_the_run_voids_the_open_task(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    workflow_runs_repo().request_cancel(root)
    assert _tick(root).state == "cancelled"
    assert _task(root)["state"] == "cancelled"
    with pytest.raises(TaskClosed):
        human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "agree"})


def test_handing_the_workflow_over_voids_the_open_task(svc):
    from src.repositories import workflows_repo
    from src.workflows import lifecycle

    saved, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    task = _task(root)
    with workflows_repo().engine.begin() as conn:
        result = lifecycle.handover_in(conn, saved["artifact_id"], OTHER, OWNER)
    assert result["tasks_voided"] == 1
    assert _task(root)["state"] == "cancelled"
    with pytest.raises(TaskClosed):
        human_tasks.answer_task(task_id=task["id"], user_id=OTHER, answer={"verdict": "agree"})


def test_a_test_run_asks_the_person_who_started_it_and_never_the_named_person(svc):
    _, activation = _save(svc, ASK)
    root = _root(activation, mode="test")
    _tick(root)
    task = _task(root)
    assert task["assignee_user_id"] == OWNER
    assert _notices(OTHER) == []
    assert human_tasks.list_pending(OWNER)[0]["test_run"] is True


def test_a_binding_that_names_nobody_fails_the_step_instead_of_waiting(svc):
    _, activation = _save(svc, ASK.replace("wf-other", "nobody@example.com"))
    root = _root(activation)
    result = _tick(root)
    assert result.state == "failed"
    assert "names nobody" in _steps(root)["ask"]["decision"]["error"]


def test_the_task_routes_list_answer_and_follow_the_switch(state_backend, seeded_app_both, switch):
    from tests.db_pg.test_artifacts_api_pg import _auth

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    assert c.get("/api/workflow-tasks", headers=tok).json() == {"data": []}
    unknown = c.post("/api/workflow-tasks/wht-none/answer", json={"answer": {"answer": "x"}}, headers=tok)
    assert (unknown.status_code, unknown.json()["detail"]["error"]) == (409, "task_closed")
    assert c.post("/api/workflow-tasks/wht-none/answer", json={"answer": "x"}, headers=tok).status_code == 422
    switch["on"] = False
    assert c.get("/api/workflow-tasks", headers=tok).status_code == 404
    assert c.post("/api/workflow-tasks/wht-none/answer", json={"answer": {}}, headers=tok).status_code == 404
