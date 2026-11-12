from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api.agent_runtime import AgentRunDetailOut, AgentRunOut, _serialize_run


def _row(**over):
    return {
        "id": "run_1",
        "agent_id": "ag_1",
        "trigger_kind": "chat",
        "status": "succeeded",
        "started_at": datetime(2026, 10, 8, tzinfo=UTC),
        **over,
    }


@pytest.mark.parametrize("engine", ["claude-code", "copilot", "kai-agent", "agnes-tools"])
def test_a_finished_run_serialises_why_it_ended_without_turn_identity(engine):
    row = _row(
        compactions=2,
        end_detail={
            "v": 1,
            "engine": engine,
            "turn_id": "t-secret-id",
            "seq": 4,
            "final": True,
            "terminal_observed": True,
            "result_subtype": "success",
            "stop_reason": "end_turn",
            "terminal_reason": "completed",
            "num_turns": 5,
            "is_error": False,
            "background_tasks_pending": 1,
            "compactions_complete": True,
        },
    )
    body = _serialize_run(row)
    assert body["end_reason"] == "background_wait"
    assert body["compactions"] == 2
    assert body["end_detail"]["stop_reason"] == "end_turn"
    assert body["end_detail"]["compactions_complete"] is True
    assert "turn_id" not in body["end_detail"] and "seq" not in body["end_detail"]
    parsed = AgentRunDetailOut(**body, prompt=None, outcome=None)
    listed = AgentRunOut(**body)
    assert listed.end_detail is not None and listed.end_detail.engine == engine
    assert parsed.end_reason == "background_wait"
    assert parsed.end_detail is not None and parsed.end_detail.num_turns == 5


def test_a_row_recorded_before_the_feature_reads_unknown_with_no_count():
    body = _serialize_run(_row())
    assert body["end_reason"] == "unknown"
    assert body["compactions"] is None
    assert body["end_detail"] is None
    AgentRunOut(**body)


def test_a_running_run_has_no_end_reason():
    body = _serialize_run(_row(status="running", compactions=1))
    assert body["end_reason"] is None
    assert body["compactions"] == 1


def test_a_malformed_stored_detail_cannot_leak_into_the_response():
    body = _serialize_run(_row(end_detail={"stop_reason": "<b>x</b>", "engine": "evil", "errors": ["secret"]}))
    assert body["end_detail"]["stop_reason"] == "other"
    assert body["end_detail"]["engine"] is None
    assert "secret" not in str(body["end_detail"])
