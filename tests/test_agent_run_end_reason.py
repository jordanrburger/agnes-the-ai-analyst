from __future__ import annotations

import json
import typing

import pytest

from src.agent_runs import END_REASONS, coerce_end_detail, end_reason, public_end_detail


def _detail(**over):
    base = {
        "engine": "claude-code",
        "turn_id": "t1",
        "seq": 2,
        "final": True,
        "terminal_observed": True,
        "result_subtype": "success",
        "stop_reason": "end_turn",
        "terminal_reason": "completed",
        "num_turns": 3,
        "is_error": False,
        "context_exhausted": False,
        "result_attributed": True,
        "background_tasks_pending": 0,
        "compactions_complete": True,
    }
    base.update(over)
    return base


_ABORTED_AFTER_YIELD = _detail(engine="copilot", is_error=True, terminal_reason="aborted_streaming")


def _row(status="succeeded", error_code=None, end_detail=None, **over):
    return {"status": status, "error_code": error_code, "end_detail": end_detail, **over}


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (_row("queued"), None),
        (_row("running", end_detail=_detail()), None),
        (_row("failed", "start_deadline_passed"), "not_started"),
        (_row("needs_input"), "waiting_for_input"),
        (_row("expired"), "waiting_for_input"),
        (_row("failed", "human_input_timeout"), "waiting_for_input"),
        (_row("cancelled", "cancelled_by_user"), "cancelled"),
        (_row("cancelled", "session_purged"), "cancelled"),
        (_row("failed", "wait_exhausted"), "timed_out"),
        (_row("failed", end_detail=_detail(engine="copilot", local_cause="idle_timeout")), "timed_out"),
        (_row("succeeded", end_detail=_detail(engine="copilot", local_cause="tool_call_budget")), "budget_exhausted"),
        (_row("failed", end_detail=_detail(engine="copilot", local_cause="max_turns")), "max_turns"),
        (_row("failed", end_detail=_detail(engine="copilot", local_cause="model_policy_violation")), "refused"),
        (_row("failed", "run_budget_exhausted"), "budget_exhausted"),
        (_row("failed", "budget_exhausted", end_detail=_detail(local_cause="budget_exhausted")), "budget_exhausted"),
        (_row("succeeded", end_detail=_detail(local_cause="run_budget_exhausted")), "budget_exhausted"),
        (_row("failed", end_detail=_detail(result_subtype="error_max_budget_usd")), "budget_exhausted"),
        (_row("succeeded", end_detail=_detail(local_cause="turn_spend_fuse")), "budget_exhausted"),
        (_row("succeeded", end_detail=_detail(result_subtype="error_max_turns")), "max_turns"),
        (_row("succeeded", end_detail=_detail(terminal_reason="max_turns")), "max_turns"),
        (_row("failed", end_detail=_detail(context_exhausted=True, is_error=True)), "context_exhausted"),
        (_row("failed", "job_failed", end_detail=_detail()), "error"),
        (_row("succeeded", end_detail=_detail(is_error=True)), "error"),
        (_row("succeeded", end_detail=_detail(result_subtype="error_during_execution")), "error"),
        (
            _row("failed", end_detail=_detail(local_cause="turn_crashed", terminal_observed=False)),
            "error",
        ),
        (_row("succeeded", end_detail=_detail(stop_reason="max_tokens")), "output_truncated"),
        (_row("succeeded", end_detail=_detail(stop_reason="refusal")), "refused"),
        (_row("succeeded", end_detail=_detail(terminal_reason="aborted_streaming")), "interrupted"),
        (_row("succeeded", end_detail=_detail(terminal_reason="aborted_tools")), "interrupted"),
        (_row("succeeded", end_detail=_detail(background_tasks_pending=2)), "background_wait"),
        (_row("succeeded", end_detail=_detail()), "completed"),
        (_row("succeeded", end_detail=_detail(stop_reason=None, terminal_reason="completed")), "completed"),
        (_row("succeeded", end_detail=_detail(stop_reason=None, terminal_reason=None)), "completed"),
        (_row("succeeded", end_detail=_ABORTED_AFTER_YIELD, task_yield="deliver"), "completed"),
        (_row("succeeded", end_detail=_ABORTED_AFTER_YIELD, task_yield="ask"), "waiting_for_input"),
        (_row("succeeded", end_detail=_ABORTED_AFTER_YIELD, task_yield=None), "error"),
        (_row("failed", "copilot_error", end_detail=_ABORTED_AFTER_YIELD, task_yield="deliver"), "error"),
    ],
)
def test_end_reason_table(row, expected):
    assert end_reason(row) == expected


@pytest.mark.parametrize(
    "row",
    [
        _row("succeeded"),
        _row("succeeded", end_detail={}),
        _row("succeeded", end_detail=_detail(final=False)),
        _row("succeeded", end_detail=_detail(result_attributed=False)),
        _row("succeeded", end_detail=_detail(terminal_observed=False)),
        _row("succeeded", end_detail=_detail(stop_reason="something-new")),
        _row("succeeded", end_detail=_detail(stop_reason="other")),
        _row("succeeded", end_detail=_detail(stop_reason="tool_use")),
        _row("succeeded", end_detail=_detail(stop_reason="pause_turn")),
        _row("succeeded", end_detail=_detail(terminal_reason="something-new")),
        _row("succeeded", end_detail=_detail(result_subtype="something-new")),
        _row("succeeded", end_detail=_detail(result_subtype="error_max_structured_output_retries")),
        _row("succeeded", end_detail=_detail(stop_reason=None, terminal_reason=None, result_subtype=None)),
    ],
)
def test_missing_or_unrecognised_terminal_evidence_is_unknown_never_completed(row):
    assert end_reason(row) == "unknown"


def test_premature_end_of_stream_is_unknown():
    kai_eof = _detail(
        engine="kai-agent",
        terminal_observed=False,
        stop_reason=None,
        terminal_reason=None,
        result_subtype=None,
        compactions_complete=False,
        background_tasks_pending=None,
    )
    assert end_reason(_row("succeeded", end_detail=kai_eof)) == "unknown"


def test_a_kai_clean_finish_is_completed():
    kai = _detail(
        engine="kai-agent",
        result_subtype=None,
        terminal_reason=None,
        num_turns=None,
        background_tasks_pending=None,
        compactions_complete=False,
    )
    assert end_reason(_row("succeeded", end_detail=kai)) == "completed"


def test_a_human_input_timeout_outranks_the_abort_the_sdk_reports():
    detail = _detail(local_cause="human_input_timeout", terminal_reason="aborted_streaming")
    assert end_reason(_row("succeeded", end_detail=detail)) == "waiting_for_input"


def test_a_cancel_request_outranks_the_abort_the_sdk_reports():
    detail = _detail(local_cause="cancel_requested", terminal_reason="aborted_streaming")
    assert end_reason(_row("succeeded", end_detail=detail)) == "cancelled"


def test_a_failed_run_with_background_tasks_is_an_error_not_a_wait():
    assert end_reason(_row("failed", "job_failed", end_detail=_detail(background_tasks_pending=3))) == "error"


def test_a_step_level_stop_reason_without_a_terminal_event_is_not_a_definite_outcome():
    for stop in ("max_tokens", "refusal"):
        detail = _detail(engine="kai-agent", stop_reason=stop, terminal_observed=False)
        assert end_reason(_row("succeeded", end_detail=detail)) == "unknown"


def test_truncation_outranks_pending_background_work():
    detail = _detail(stop_reason="max_tokens", background_tasks_pending=1)
    assert end_reason(_row("succeeded", end_detail=detail)) == "output_truncated"


def test_every_end_reason_is_in_the_rest_vocabulary():
    from app.api.agent_runtime import EndReasonName

    assert typing.get_args(EndReasonName) == END_REASONS


def test_coerce_drops_unknown_keys_and_content():
    out = coerce_end_detail(
        {
            "engine": "claude-code",
            "turn_id": "t1",
            "seq": 1,
            "errors": ["the customer said something private"],
            "message": "free text",
            "tool_names": ["Bash"],
        }
    )
    assert out is not None
    assert set(out) == {
        "v",
        "engine",
        "turn_id",
        "seq",
        "final",
        "terminal_observed",
        "local_cause",
        "result_subtype",
        "stop_reason",
        "terminal_reason",
        "num_turns",
        "is_error",
        "api_error_status",
        "context_exhausted",
        "result_attributed",
        "background_tasks_pending",
        "compactions_complete",
        "sandbox_restarts",
    }
    assert "private" not in json.dumps(out)


def test_copilot_diagnostics_retains_only_bounded_numeric_metadata_privately():
    raw = _detail(
        engine="copilot",
        copilot_diagnostics={
            "runner_origin_ns": 123456789,
            "runner_pid": 42,
            "wheel_wait_ms": 0,
            "sdk_start_ms": 17.25,
            "mcp_agnes_tools_count": 12,
            "maintenance_failures": 2,
            "maintenance_cancellations": 1,
            "maintenance_uncertainties": 3,
            "executor_retired": 1,
            "unpaired_tool_calls": 4,
            "tool_denials": 5,
            "maintenance_attempt_id": "private-native-id",
            "session_open_ms": -1,
            "workspace_wait_ms": float("nan"),
            "relay_start_ms": float("inf"),
            "runner_ready_ms": True,
            "mcp_foundation_tools_count": 100001,
            "session_list_ms": "private context",
            "messages": "private context",
        },
    )
    out = coerce_end_detail(raw)
    assert out["copilot_diagnostics"] == {
        "runner_origin_ns": 123456789,
        "runner_pid": 42,
        "wheel_wait_ms": 0,
        "sdk_start_ms": 17.25,
        "mcp_agnes_tools_count": 12,
        "maintenance_failures": 2,
        "maintenance_cancellations": 1,
        "maintenance_uncertainties": 3,
        "executor_retired": 1,
        "unpaired_tool_calls": 4,
        "tool_denials": 5,
    }
    assert "copilot_diagnostics" not in public_end_detail(out)
    assert "copilot_diagnostics" not in coerce_end_detail({**raw, "engine": "claude-code"})


def test_coerce_maps_out_of_vocabulary_values_to_other_and_clamps_numbers():
    out = coerce_end_detail(
        {
            "engine": "unheard-of",
            "stop_reason": "<script>",
            "terminal_reason": 7,
            "result_subtype": "x" * 5000,
            "local_cause": "mystery",
            "num_turns": 10**9,
            "api_error_status": 7,
            "background_tasks_pending": -4,
            "seq": 0,
            "is_error": "yes",
            "turn_id": "t" * 500,
        }
    )
    assert out["engine"] is None
    assert out["stop_reason"] == "other"
    assert out["terminal_reason"] == "other"
    assert out["result_subtype"] == "other"
    assert out["local_cause"] == "other"
    assert out["num_turns"] == 100_000
    assert out["api_error_status"] == 100
    assert out["background_tasks_pending"] == 0
    assert out["is_error"] is None
    assert len(out["turn_id"]) == 64
    assert out["seq"] == 1


def test_coerce_output_stays_inside_two_kilobytes_for_the_worst_case():
    worst = coerce_end_detail(
        {
            "engine": "claude-code",
            "turn_id": "t" * 10_000,
            "seq": 10**12,
            "final": True,
            "terminal_observed": True,
            "local_cause": "turn_crashed",
            "result_subtype": "error_max_structured_output_retries",
            "stop_reason": "model_context_window_exceeded",
            "terminal_reason": "aborted_streaming",
            "num_turns": 10**12,
            "is_error": True,
            "api_error_status": 599,
            "context_exhausted": True,
            "result_attributed": True,
            "background_tasks_pending": 10**12,
            "compactions_complete": True,
        }
    )
    assert len(json.dumps(worst)) < 2048


def test_coerce_rejects_a_non_mapping():
    assert coerce_end_detail(None) is None
    assert coerce_end_detail("final") is None
    assert coerce_end_detail(["x"]) is None


def test_public_detail_hides_turn_identity_and_sequence():
    public = public_end_detail(_detail())
    assert public is not None
    assert "turn_id" not in public and "seq" not in public and "v" not in public and "final" not in public
    assert public["stop_reason"] == "end_turn"
    assert public["compactions_complete"] is True
    assert public_end_detail(None) is None


@pytest.mark.parametrize(
    "task_state, expected",
    [
        ({"task_still_waiting": True}, "task_waiting"),
        ({"task_still_waiting": False}, None),
        ({}, "task_waiting"),
    ],
)
def test_a_schedule_line_reports_a_wait_yielded_run_as_waiting_only_until_its_task_resumes(task_state, expected):
    from app.services.agent_activity import _run

    run = {"id": "r1", "status": "succeeded", "outcome_json": {"_agnes_yield": "wait"}, **task_state}
    assert _run(run)["end_reason"] == expected


def test_a_schedule_line_leaves_a_plain_finished_run_without_an_end_reason():
    from app.services.agent_activity import _run

    assert _run({"id": "r1", "status": "succeeded", "outcome_json": {"x": 1}})["end_reason"] is None
