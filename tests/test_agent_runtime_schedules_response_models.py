from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api.agent_runtime import AgentRunDetailOut, AgentRunOut, _serialize_run
from app.api.agent_schedules import ScheduleOut, _serialize


def _run_row() -> dict:
    now = datetime.now(UTC)
    return {
        "id": "run_1",
        "agent_id": "agent_1",
        "trigger_kind": "schedule",
        "trigger_ref": "sched_1",
        "triggered_by_user_id": None,
        "status": "failed",
        "attention_reason": "tool_denied",
        "summary": "did a thing",
        "session_id": "sess_1",
        "job_id": "job_1",
        "error_code": "E1",
        "error_message": "boom",
        "tokens_input": 10,
        "tokens_output": 20,
        "tokens_cache_read": 1,
        "tokens_cache_creation": 2,
        "cost_usd": 0.05,
        "started_at": now,
        "finished_at": now,
        "duration_ms": 1200,
        "acknowledged_at": None,
        "acknowledged_by": None,
        "prompt": "do the thing",
        "outcome_json": {"external_outcome": {"kind": "pr_merged"}},
    }


def test_agent_run_out_keeps_every_field_serialize_run_returns():
    row = _run_row()
    expected = _serialize_run(row)

    dumped = AgentRunOut.model_validate(expected).model_dump()

    assert dumped == expected


@pytest.mark.parametrize("outcome", [[1, "two", {"three": 3}], "done", 42, 1.5, True, None])
def test_agent_run_detail_out_accepts_any_json_outcome(outcome):
    row = {**_run_row(), "outcome_json": outcome}
    expected = {**_serialize_run(row), "prompt": row.get("prompt"), "outcome": outcome}

    dumped = AgentRunDetailOut.model_validate(expected).model_dump()

    assert dumped == expected


def test_schedule_out_keeps_every_field_serialize_returns():
    row = {
        "id": "sched_1",
        "agent_id": "agent_1",
        "name": "morning-briefing",
        "schedule": "cron 0 9 * * *",
        "prompt": "summarize overnight",
        "enabled": True,
        "response_format": {"type": "object"},
        "last_run_at": datetime.now(UTC),
        "last_status": "enqueued",
        "last_job_id": "job_7",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    expected = _serialize(row)

    dumped = ScheduleOut.model_validate(expected).model_dump()

    assert dumped == expected


def test_schedule_out_honours_the_duckdb_response_format_default():
    row = {
        "id": "sched_1",
        "agent_id": "agent_1",
        "name": "morning-briefing",
        "schedule": "cron 0 9 * * *",
        "prompt": "summarize overnight",
        "enabled": True,
        "last_run_at": None,
        "last_status": None,
        "last_job_id": None,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    expected = _serialize(row)
    assert expected["response_format"] is None

    dumped = ScheduleOut.model_validate(expected).model_dump()

    assert dumped == expected
