from __future__ import annotations

import pytest

from src.workflows import human_tasks
from src.workflows.step_waits import add_waits_for
from tests.db_pg.test_workflow_human_tasks_pg import (  # noqa: F401
    ASK,
    ESCALATING,
    OTHER,
    OWNER,
    _a_day_later,
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _root,
    _save,
    _steps,
    _task,
    _tick,
    svc,
    switch,
)

pytestmark = pytest.mark.pg_only


def _seen_by(root: str, caller: str) -> dict:
    steps = [dict(step) for step in _steps(root).values()]
    add_waits_for(steps, caller)
    return steps[0]


def test_a_person_step_says_whom_it_waits_for_and_whether_that_is_the_viewer(svc):  # noqa: F811
    _, activation = _save(svc, ASK)
    root = _root(activation)
    _tick(root)
    waits = {"kind": "question", "who": "person", "name": OTHER, "either": False}
    assert _seen_by(root, OTHER)["waits_for"] == {**waits, "you": True}
    assert _seen_by(root, OWNER)["waits_for"] == {**waits, "you": False}

    human_tasks.answer_task(task_id=_task(root)["id"], user_id=OTHER, answer={"verdict": "agree"})
    assert _seen_by(root, OWNER)["waits_for"] is None


def test_a_question_escalated_to_a_second_person_waits_for_either_of_them(svc):  # noqa: F811
    _, activation = _save(svc, ESCALATING)
    root = _root(activation)
    _tick(root)
    _a_day_later(root)
    _tick(root)
    assert _task(root)["escalation_mode"] == "add"
    waits = {"kind": "question", "who": "person", "name": f"{OTHER} or {OWNER}", "either": True}
    assert _seen_by(root, OWNER)["waits_for"] == {**waits, "you": True}
    assert _seen_by(root, OTHER)["waits_for"] == {**waits, "you": True}
