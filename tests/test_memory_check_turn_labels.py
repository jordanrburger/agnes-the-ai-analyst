from __future__ import annotations

from app.chat.turn_context import TurnRecord, turn_labels


def test_check_runner_turns_are_corporate_memory_work():
    assert turn_labels("api", "memory-check-runner@system.local") == ("corporate_memory", "memory_check_run")
    assert turn_labels("web", "Memory-Check-Runner@system.local ") == ("corporate_memory", "memory_check_run")
    assert turn_labels("api", "ana@example.com") == ("agent_api", "completion")
    assert turn_labels("web", None) == ("chat", "completion")


def test_an_old_record_without_purpose_still_parses():
    record = TurnRecord.from_json(
        '{"turn_id": "t1", "trace_id": null, "span_id": null, "started_at": "x", '
        '"user_id": null, "agent_id": null, "surface": "api", "workload": "agent_api"}'
    )
    assert record is not None and record.purpose is None


def test_a_record_round_trips_its_purpose():
    record = TurnRecord(
        turn_id="t1",
        trace_id=None,
        span_id=None,
        started_at="x",
        user_id=None,
        agent_id=None,
        surface="api",
        workload="corporate_memory",
        purpose="memory_check_run",
    )
    assert TurnRecord.from_json(record.to_json()).purpose == "memory_check_run"


def test_the_broker_labels_a_check_completion_with_its_purpose():
    from app.api.broker import _completion_context

    turn = TurnRecord(
        turn_id="t1",
        trace_id=None,
        span_id=None,
        started_at="x",
        user_id="u",
        agent_id=None,
        surface="api",
        workload="corporate_memory",
        purpose="memory_check_run",
    )
    ctx = _completion_context({"session_id": "s1"}, agent_row=None, caller_user_id="u", turn=turn)
    assert (ctx.workload, ctx.purpose) == ("corporate_memory", "memory_check_run")
    assert (
        _completion_context({"session_id": "s1"}, agent_row=None, caller_user_id="u", turn=None).purpose == "completion"
    )
