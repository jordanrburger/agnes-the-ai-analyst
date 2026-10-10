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
