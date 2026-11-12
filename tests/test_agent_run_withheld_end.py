from __future__ import annotations

from datetime import UTC, datetime

from app.api.agent_runtime import _serialize_run, _withhold_content


def test_a_run_started_by_someone_else_withholds_how_it_ended():
    row = {
        "id": "run_1",
        "agent_id": "ag_1",
        "trigger_kind": "chat",
        "status": "succeeded",
        "started_at": datetime(2026, 10, 8, tzinfo=UTC),
        "compactions": 3,
        "end_detail": {"final": True, "terminal_observed": True, "stop_reason": "end_turn"},
    }
    body = _withhold_content(_serialize_run(row))
    assert body["end_reason"] is None
    assert body["compactions"] is None
    assert body["end_detail"] is None
    assert body["content_withheld"] is True


def test_started_by_calls_only_the_owners_schedule_runs_the_owners():
    from app.api.agent_runtime import _started_by

    def run(by):
        return {"trigger_kind": "schedule", "owner_user_id": "u_dana", "triggered_by_user_id": by}

    assert _started_by(run(None), "u_tomas") == "owner"
    assert _started_by(run("u_dana"), "u_tomas") == "owner"
    assert _started_by(run("u_admin"), "u_tomas") == "someone"
    assert _started_by(run("u_tomas"), "u_tomas") == "you"
    chat = {"trigger_kind": "chat", "owner_user_id": "u_dana", "triggered_by_user_id": None}
    assert _started_by(chat, "u_tomas") == "someone"
