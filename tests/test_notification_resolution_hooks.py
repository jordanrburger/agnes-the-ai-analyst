from __future__ import annotations

import pytest


@pytest.fixture
def resolved(monkeypatch):
    calls: list[tuple] = []

    def fake_target(
        kind, target_type, target_id=None, resolution=None, *, user_id=None, except_event_key=None, by_user_id=None
    ):
        calls.append(("target", kind, target_type, target_id, resolution, user_id))

    def fake_key(event_key, resolution=None, *, by_user_id=None):
        calls.append(("key", event_key, resolution))

    monkeypatch.setattr("app.notifications.resolve_target_notifications", fake_target)
    monkeypatch.setattr("app.notifications.resolve_notifications", fake_key)
    return calls


def test_dismissing_everything_marks_every_schedule_of_that_owner_handled(resolved):
    from app.services.agent_attention_notify import resolve_schedule_attention

    resolve_schedule_attention(None, "Dismissed", owner_id="u1")
    assert resolved == [("target", "agent_schedule_attention", "agent_schedule", None, "Dismissed", "u1")]


def test_an_approval_closes_every_hold_of_that_version(resolved):
    from src.artifacts.code_review import _resolve_holds

    _resolve_holds("a1", 3, "Approved by Petr", keep="approved")
    assert [c[1] for c in resolved] == [
        "code_review:a1:3:flagged",
        "code_review:a1:3:needs_admin",
        "code_review:a1:3:error",
    ]


def test_deleting_an_agent_closes_the_to_dos_of_each_of_its_schedules(monkeypatch):
    from unittest.mock import MagicMock

    import app.api.agents_admin as owner_mod

    for name in dir(owner_mod):
        if name.endswith("_repo"):
            monkeypatch.setattr(owner_mod, name, lambda: MagicMock())
    monkeypatch.setattr(owner_mod, "object_store", lambda: MagicMock())
    schedules = MagicMock()
    schedules.list_for_agent.return_value = [{"id": "sch_1"}, {"id": "sch_2"}]
    monkeypatch.setattr(owner_mod, "agent_schedules_repo", lambda: schedules)
    closed: list[tuple] = []
    monkeypatch.setattr(owner_mod, "resolve_schedule_attention", lambda sid, outcome: closed.append((sid, outcome)))

    owner_mod._cascade_delete_agent_resources("agent_1")

    assert closed == [("sch_1", "Agent deleted"), ("sch_2", "Agent deleted")]
    schedules.delete_for_agent.assert_called_once_with("agent_1")


class _Attention:
    def __init__(self, counts):
        self.counts = counts

    def count_attention_by_schedule(self, owner_id):
        return self.counts


def test_a_dismiss_closes_the_schedule_to_do_only_once_nothing_else_is_waiting(resolved, monkeypatch):
    from app.services.agent_attention_notify import resolve_if_settled

    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Attention({"sch_1": 1}))
    resolve_if_settled("sch_1", "u1", "Dismissed")
    assert resolved == []

    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Attention({}))
    resolve_if_settled("sch_1", "u1", "Dismissed")
    assert resolved == [("target", "agent_schedule_attention", "agent_schedule", "sch_1", "Dismissed", "u1")]


def test_a_settled_check_that_fails_never_raises(resolved, monkeypatch):
    from app.services.agent_attention_notify import resolve_if_settled

    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr("src.repositories.agent_runs_repo", broken)
    resolve_if_settled("sch_1", "u1", "Dismissed")
    assert resolved == []
