from __future__ import annotations

import pytest

from app.chat import agent_jobs, agent_outcome
from app.chat.agent_run_close import parse_mandate_refused_error, run_close_terms


@pytest.fixture
def switch_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == agent_jobs.DURABLE_RUNS_SWITCH else real(name)
    )


def test_the_switch_is_off_by_default():
    from app.switches import get_switch, switch_value

    assert get_switch(agent_jobs.DURABLE_RUNS_SWITCH).default is False
    assert switch_value(agent_jobs.DURABLE_RUNS_SWITCH) is False
    assert agent_jobs.durable_runs_enabled() is False


def test_the_switch_on_a_duckdb_instance_keeps_the_legacy_path(switch_on, monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert agent_jobs.durable_runs_enabled() is False


def test_the_switch_with_chat_off_keeps_the_legacy_path(switch_on, monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.artifacts.watches.agent_runs_available", lambda: False)
    assert agent_jobs.durable_runs_enabled() is False


def test_the_switch_on_postgres_with_chat_creates_durable_runs(switch_on, monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.artifacts.watches.agent_runs_available", lambda: True)
    assert agent_jobs.durable_runs_enabled() is True


def test_agent_run_is_registered_only_where_a_chat_manager_lives():
    from app.chat.manager import set_current_chat_manager
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import AGENT_LANE, JOB_KINDS, LIGHT_LANE

    JOB_KINDS.pop("agent_run", None)
    set_current_chat_manager(None)
    register_all_kinds()
    assert "agent_run" not in JOB_KINDS
    assert JOB_KINDS["agent-job-sweep"].lane == LIGHT_LANE

    set_current_chat_manager(object())
    try:
        register_all_kinds()
    finally:
        set_current_chat_manager(None)
    kind = JOB_KINDS["agent_run"]
    assert (kind.lane, kind.takes_claim, kind.retry_in_seconds) == (AGENT_LANE, True, None)


def test_the_sweep_has_a_one_minute_scheduler_row_on_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == "agent-job-sweep")
    assert (row[1], row[2], row[5]) == ("every 1m", "/api/jobs", _ENQUEUE_BODIES["agent-job-sweep"])


def test_a_mandate_refusal_closes_its_run_cancelled_with_its_own_code():
    class _Refused:
        code = "allowance_frozen"
        status = 403

        def __str__(self) -> str:
            return "the allowance is frozen"

    error = agent_outcome.mandate_refused_error(_Refused())
    assert parse_mandate_refused_error(error) == {
        "code": "allowance_frozen",
        "message": "the allowance is frozen",
        "status": 403,
    }
    run_status, fields = run_close_terms({"id": "j", "payload_json": {}}, "failed", error=error)
    assert (run_status, fields["error_code"], fields["error_message"]) == (
        "cancelled",
        "mandate_refused",
        "the allowance is frozen",
    )


def test_classification_order_is_turn_failure_then_evaluator_then_schema():
    failed_turn = {"chat_id": "c", "answer": "", "error": {"kind": "budget", "message": "over"}}
    usage = {"input": 1}
    outcome = agent_outcome.classify(failed_turn, usage, {"type": "object"}, agent_outcome.AnswerCheck(ok=False))
    assert (outcome.failure, outcome.code, agent_outcome.http_status(outcome)) == ("turn_failed", "budget", 502)
    assert agent_outcome.failure_body(outcome) == {
        "code": "budget",
        "message": "over",
        "session_id": "c",
        "usage": usage,
    }

    answered = {"chat_id": "c", "answer": "a", "error": None}
    fault = agent_outcome.classify(
        answered, usage, {"type": "object"}, agent_outcome.AnswerCheck(ok=False, evaluator_fault=RuntimeError("x"))
    )
    assert (fault.failure, agent_outcome.http_status(fault)) == ("evaluator_unavailable", 503)
    assert agent_outcome.failure_body(fault)["raw_answer"] == "a"

    bad = agent_outcome.classify(answered, usage, {"type": "object"}, agent_outcome.AnswerCheck(ok=False, error="no"))
    status, result, error = agent_outcome.job_terms(bad)
    assert (status, result) == ("failed", None)
    assert error.startswith("schema_validation_failed: ")

    good = agent_outcome.classify(
        answered, usage, {"type": "object"}, agent_outcome.AnswerCheck(ok=True, parsed={"k": 1})
    )
    assert agent_outcome.job_terms(good) == (
        "done",
        {"answer": "a", "session_id": "c", "usage": usage, "timed_out": False, "parsed": {"k": 1}},
        None,
    )
