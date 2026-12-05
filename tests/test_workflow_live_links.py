from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import approvals as A
from src.workflows import human_tasks as H
from src.workflows import instance_watch as W


def test_the_run_detail_names_the_version_its_run_used(monkeypatch):
    from app.api import workflow_runs as R

    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: True)
    shown = {"run": {"id": "r1"}, "console": {"definition_version": 6}}
    R._add_definition_version(shown)
    assert shown["run"]["definition_version"] == 6

    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: False)
    R._add_definition_version(shown)
    assert shown["run"]["definition_version"] is None


def test_a_notice_names_the_step_by_its_title_when_it_has_one(monkeypatch):
    monkeypatch.setattr("src.workflows.notify.workflow_title", lambda _id: "Parts support")
    assert A.notice_context("a1", "clarify", A.step_title({"title": " Answer  the question "})) == (
        "Parts support · Answer the question"
    )
    assert A.notice_context("a1", "clarify", A.step_title({})) == "Parts support · step clarify"


def test_a_person_step_notice_is_titled_by_the_step(monkeypatch):
    sent = []
    monkeypatch.setattr("src.workflows.notify.deliver", lambda user, payload: sent.append(payload) or True)
    monkeypatch.setattr("src.workflows.notify.workflow_title", lambda _id: "Weekly status")
    ctx = SimpleNamespace(mode="test", artifact_id="a1", body={"title": "Check the page"})
    H.notify_assignee(ctx, {"id": "t1", "assignee_user_id": "u1", "step_name": "review", "state": "open"})
    assert (sent[0]["title"], sent[0]["body"]) == ("Check the page (test run)", "Weekly status · waits for your answer")


def test_an_escalation_notice_names_the_step_by_its_title(monkeypatch):
    sent = []
    monkeypatch.setattr("src.workflows.notify.deliver", lambda user, payload: sent.append(payload) or True)
    monkeypatch.setattr("src.workflows.notify.workflow_title", lambda _id: "Weekly status")
    monkeypatch.setattr(H, "_person_name", lambda user_id: {"u1": "Dana", "u2": "Bo"}[user_id])
    ctx = SimpleNamespace(mode="live", artifact_id="a1", body={"title": "Check the page"})
    task = {"id": "t1", "assignee_user_id": "u1", "escalated_to_user_id": "u2", "step_name": "review", "state": "open"}
    H.notify_people(ctx, task)
    escalated = [payload["body"] for payload in sent if "escalated" in payload["title"]]
    assert escalated == [
        "Weekly status · Check the page · Dana was asked first",
        "Weekly status · Check the page · Bo can answer it too; the first answer counts",
    ]


@pytest.mark.parametrize(("owner", "page"), [(False, "/workflows"), (True, "/admin/service-workflows")])
def test_a_task_links_to_its_root_run_for_who_may_open_it(monkeypatch, owner, page):
    from src.workflows.engine import runs as E

    root = {"id": "root1", "artifact_id": "wf1", "owner_user_id": "o"}
    monkeypatch.setattr(E, "run_for", lambda run_id: root)
    monkeypatch.setattr(E, "authorize_run", lambda *a, **k: root)
    monkeypatch.setattr("src.workflows.exposure.is_instance_owner", lambda _u: owner)
    assert H.run_url({"id": "u"}, "u", {"root_run_id": "root1"}) == f"{page}/wf1?tab=runs&run=root1"

    def refuse(*a, **k):
        raise E.RunRefused("insufficient_level", "no", 403)

    monkeypatch.setattr(E, "authorize_run", refuse)
    assert H.run_url({"id": "u"}, "u", {"root_run_id": "root1"}) is None


@pytest.mark.parametrize(
    ("level", "deputy", "url"),
    [("read", False, "/workflows/wf1"), (None, True, "/workflows/wf1"), (None, False, None)],
)
def test_a_task_links_to_its_workflow_only_for_who_may_open_it(monkeypatch, level, deputy, url):
    artifact = {"id": "wf1", "status": "active"}
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: SimpleNamespace(get=lambda _id: artifact))
    monkeypatch.setattr(
        "src.repositories.workflow_authority_repo",
        lambda: SimpleNamespace(is_active_deputy=lambda *a: deputy),
    )
    monkeypatch.setattr(
        "src.repositories.workflows_repo", lambda: SimpleNamespace(get=lambda _id: {"owner_user_id": "o"})
    )
    monkeypatch.setattr("src.workflows.exposure.is_instance_owner", lambda _u: False)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, art: level)
    assert H.workflow_url({"id": "u"}, "u", "wf1") == url


def test_the_keeps_failing_notice_opens_the_failing_run(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        "app.services.service_problems.report_problems", lambda source, problems, **k: seen.setdefault(source, k)
    )
    W._report(W.OUTAGE_SOURCE, "wf1", [], {"title": "Demo sync", "run_id": "run9"})
    W._report(W.STALE_SOURCE, "wf1", [], {"title": "Demo sync", "run_id": "run9"})
    assert seen["workflow:wf1"]["url"] == "/admin/service-workflows/wf1?tab=runs&run=run9"
    assert seen["workflow-stale:wf1"]["url"] == "/admin/service-workflows/wf1"
