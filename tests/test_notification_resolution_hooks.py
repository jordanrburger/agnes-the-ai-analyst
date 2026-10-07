from __future__ import annotations

import pytest


@pytest.fixture
def resolved(monkeypatch):
    calls: list[tuple] = []

    def fake_target(kind, target_type, target_id=None, resolution=None, *, user_id=None):
        calls.append(("target", kind, target_type, target_id, resolution, user_id))

    def fake_key(event_key, resolution=None):
        calls.append(("key", event_key, resolution))

    monkeypatch.setattr("app.notifications.resolve_target_notifications", fake_target)
    monkeypatch.setattr("app.notifications.resolve_notifications", fake_key)
    return calls


class _Runs:
    def __init__(self, run):
        self.run = run

    def get_by_job_id(self, job_id):
        return self.run


def test_a_later_successful_run_marks_the_schedule_handled(resolved, monkeypatch):
    from app.services import agent_attention_notify as notify

    monkeypatch.setattr(
        "src.repositories.agent_runs_repo", lambda: _Runs({"trigger_kind": "schedule", "trigger_ref": "sch_1"})
    )
    notify.resolve_after_success("job_1")
    assert resolved == [
        ("target", "agent_schedule_attention", "agent_schedule", "sch_1", "A later run succeeded", None)
    ]


def test_a_successful_run_that_no_schedule_started_changes_nothing(resolved, monkeypatch):
    from app.services import agent_attention_notify as notify

    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Runs({"trigger_kind": "api"}))
    notify.resolve_after_success("job_1")
    assert resolved == []


def test_dismissing_everything_marks_every_schedule_of_that_owner_handled(resolved):
    from app.services.agent_attention_notify import resolve_schedule_attention

    resolve_schedule_attention(None, "Dismissed", owner_id="u1")
    assert resolved == [("target", "agent_schedule_attention", "agent_schedule", None, "Dismissed", "u1")]


def test_nothing_to_dismiss_without_a_schedule_or_an_owner(resolved):
    from app.services.agent_attention_notify import resolve_schedule_attention

    resolve_schedule_attention(None, "Dismissed")
    assert resolved == []


@pytest.mark.parametrize(
    ("status", "patch", "outcome"),
    [
        ("trashed", {"status": "trashed"}, "Moved to the bin"),
        ("draft", {"status": "draft"}, "No longer final"),
        ("final", {"expires_at": None}, "Expiry removed"),
        ("final", {"expires_at": "2026-12-01T00:00:00Z"}, "Expiry date changed"),
        ("final", {"expiry_reminder_days": 3}, "Reminder changed"),
    ],
)
def test_an_expiry_reminder_says_why_it_no_longer_applies(status, patch, outcome):
    from src.artifacts.service import _expiry_outcome

    assert _expiry_outcome(status, patch) == outcome


def test_a_new_review_result_closes_the_other_holds_of_that_version(resolved):
    from src.artifacts.code_review import _resolve_holds

    _resolve_holds("a1", 3, "Reviewed again", keep="flagged")
    assert resolved == [
        ("key", "code_review:a1:3:needs_admin", "Reviewed again"),
        ("key", "code_review:a1:3:error", "Reviewed again"),
    ]


def test_an_approval_closes_every_hold_of_that_version(resolved):
    from src.artifacts.code_review import _resolve_holds

    _resolve_holds("a1", 3, "Approved by Petr", keep="approved")
    assert [c[1] for c in resolved] == [
        "code_review:a1:3:flagged",
        "code_review:a1:3:needs_admin",
        "code_review:a1:3:error",
    ]


def test_a_resolve_by_target_on_the_duckdb_backend_does_nothing_quietly(monkeypatch):
    from app import notifications
    from src.repositories import RequiresPostgresBackend

    def _raise():
        raise RequiresPostgresBackend("notifications_inbox")

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", _raise)
    notifications.resolve_target_notifications("artifact_expiry", "artifact", "a1", "Deleted")
