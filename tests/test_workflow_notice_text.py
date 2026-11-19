from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import approvals as A
from src.workflows import notify as N


class _Artifacts:
    def __init__(self, title):
        self.title = title

    def get(self, artifact_id):
        return None if self.title is None else {"id": artifact_id, "title": self.title}


class _Inbox:
    def __init__(self):
        self.rows = []

    def add(self, **row):
        self.rows.append(row)
        return True


@pytest.fixture
def repos(monkeypatch):
    import src.repositories as R

    inbox = _Inbox()
    state = SimpleNamespace(title="Weekly report")
    monkeypatch.setattr(R, "artifacts_repo", lambda: _Artifacts(state.title))
    monkeypatch.setattr(R, "notifications_inbox_repo", lambda: inbox)
    return state, inbox


def test_the_context_names_the_workflow_and_the_step(repos):
    assert A.notice_context("a1", "update_report_alert") == "Weekly report · step update report alert"


def test_a_long_or_messy_title_is_normalised_and_clipped(repos):
    state, _ = repos
    state.title = "  Big \n\t report " + "x" * 200
    context = A.notice_context("a1", "post")
    title = context.split(" · step ")[0]
    assert len(title) == N.MAX_NOTICE_TITLE_CHARS and "\n" not in title and title.endswith("…")


def test_a_missing_title_gives_no_context(repos):
    state, _ = repos
    state.title = None
    assert A.notice_context("a1", "post") is None


def test_the_rejected_notice_keeps_the_whole_reason_after_the_context(repos):
    _, inbox = repos
    context = A.notice_context("a1", "post")
    A._owner_notice(
        "u1",
        {"id": "ap1"},
        "A workflow action was rejected",
        "r" * 900,
        context=context,
        url="/workflows/a1?tab=runs&run=r1",
    )
    row = inbox.rows[0]
    assert row["body"] == f"{context}: " + "r" * A.MAX_REASON_CHARS
    assert row["url"] == "/workflows/a1?tab=runs&run=r1"


def test_the_rejected_notice_without_a_reason_is_just_the_context(repos):
    _, inbox = repos
    A._owner_notice("u1", {"id": "ap1"}, "t", "", context="Weekly report · step post")
    assert inbox.rows[0]["body"] == "Weekly report · step post"


def test_the_agent_denial_notice_is_unchanged(repos):
    _, inbox = repos
    A._owner_notice("u1", {"id": "ap1"}, "t", "looks bad")
    assert inbox.rows[0]["body"] == "looks bad" and inbox.rows[0]["url"] is None


def test_the_url_pairs_the_owning_run_with_its_own_workflow():
    context = {"artifact_id": "child-wf", "run_id": "child-run"}
    assert A.run_notice_url(context, "ap1") == "/workflows/child-wf?tab=runs&run=child-run"


def test_the_url_falls_back_to_the_approval_page():
    assert A.run_notice_url({"artifact_id": "a1"}, "ap1") == "/workflow-approvals/ap1"


def test_a_nested_step_path_gives_the_same_leaf_name_as_the_waiting_notice(repos):
    assert A.notice_context("a1", "decide/update_report_alert") == A.notice_context("a1", "update_report_alert")
