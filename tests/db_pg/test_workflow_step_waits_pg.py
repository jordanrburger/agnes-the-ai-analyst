from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.workflows import human_tasks
from src.workflows.step_waits import add_waits_for
from tests.db_pg.test_workflow_human_tasks_pg import (  # noqa: F401
    ASK,
    ESCALATING,
    OTHER,
    OWNER,
    TO_MANAGER,
    _a_day_later,
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _manager_of_other,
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


def _directory_names(names: dict[str, str]) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        for email, name in names.items():
            conn.execute(
                sa.text(
                    "INSERT INTO user_org_attributes (email, source, name, updated_at) "
                    "VALUES (:e, 'admin', :n, now()) ON CONFLICT (email) DO UPDATE SET name = :n"
                ),
                {"e": email, "n": name},
            )


def test_a_handed_over_question_names_who_holds_it_by_the_directory_name(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr("src.people.switch.people_enabled", lambda: True)
    monkeypatch.setattr("src.directory.resolve.directory_enabled", lambda: True)
    _manager_of_other("wf-owner@example.com")
    _directory_names({"wf-other@example.com": "Dana Novak", "wf-owner@example.com": "Bo Lindqvist"})
    _, activation = _save(svc, TO_MANAGER)
    root = _root(activation)
    _tick(root)
    _a_day_later(root)
    _tick(root)
    assert _task(root)["escalation_mode"] == "hand_over"
    assert _seen_by(root, OWNER)["waits_for"] == {
        "kind": "question",
        "who": "person",
        "name": "Bo Lindqvist (handed over from Dana Novak)",
        "either": False,
        "you": True,
    }
    escalation = human_tasks.view_task(_task(root)["id"], OWNER)["escalation"]
    assert (escalation["first_person"], escalation["second_person"]) == ("Dana Novak", "Bo Lindqvist")
