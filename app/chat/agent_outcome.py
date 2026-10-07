from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

TURN_FAILED = "turn_failed"
SCHEMA_VALIDATION_FAILED = "schema_validation_failed"
EVALUATOR_UNAVAILABLE = "evaluator_unavailable"

_HTTP_STATUS = {TURN_FAILED: 502, EVALUATOR_UNAVAILABLE: 503, SCHEMA_VALIDATION_FAILED: 422}


@dataclass(frozen=True)
class AnswerCheck:
    ok: bool = True
    parsed: Any = None
    error: str | None = None
    evaluator_fault: BaseException | None = None


@dataclass(frozen=True)
class AgentOutcome:
    failure: str | None
    session_id: str
    usage: dict
    answer: Any
    code: str | None = None
    message: str | None = None
    parsed: Any = None
    has_parsed: bool = False
    timed_out: bool = False
    unattended_denials: Any = None
    unattended_denied_tool: Any = None


def turn_failed(run_result: dict) -> bool:
    return bool(run_result.get("error")) and not run_result.get("answer")


def needs_check(run_result: dict, response_format: Any) -> bool:
    return response_format is not None and not run_result.get("timed_out") and not turn_failed(run_result)


def check_answer(answer: Any, response_format: Any) -> AnswerCheck:
    from app.chat import structured_output

    try:
        ok, parsed, error = structured_output.validate(answer, response_format)
    except structured_output.EvaluatorUnavailable as exc:
        return AnswerCheck(ok=False, evaluator_fault=exc)
    return AnswerCheck(ok=ok, parsed=parsed, error=error)


def classify(run_result: dict, usage: dict, response_format: Any, check: AnswerCheck | None) -> AgentOutcome:
    common = {
        "session_id": run_result["chat_id"],
        "usage": usage,
        "answer": run_result.get("answer"),
        "timed_out": bool(run_result.get("timed_out")),
        "unattended_denials": run_result.get("unattended_denials"),
        "unattended_denied_tool": run_result.get("unattended_denied_tool"),
    }
    if turn_failed(run_result):
        error = run_result["error"] if isinstance(run_result.get("error"), dict) else {}
        code = str(error.get("kind") or TURN_FAILED)
        return AgentOutcome(failure=TURN_FAILED, code=code, message=str(error.get("message") or code), **common)
    if check is not None and check.evaluator_fault is not None:
        return AgentOutcome(
            failure=EVALUATOR_UNAVAILABLE,
            code=EVALUATOR_UNAVAILABLE,
            message=f"the answer could not be checked against the schema: {check.evaluator_fault}",
            **common,
        )
    if check is not None and response_format is not None and not check.ok:
        return AgentOutcome(
            failure=SCHEMA_VALIDATION_FAILED, code=SCHEMA_VALIDATION_FAILED, message=check.error, **common
        )
    has_parsed = check is not None and response_format is not None
    return AgentOutcome(failure=None, parsed=check.parsed if has_parsed else None, has_parsed=has_parsed, **common)


def failure_body(outcome: AgentOutcome) -> dict:
    body = {
        "code": outcome.code,
        "message": outcome.message,
        "session_id": outcome.session_id,
        "usage": outcome.usage,
    }
    if outcome.failure != TURN_FAILED:
        body["raw_answer"] = outcome.answer
    return body


def http_status(outcome: AgentOutcome) -> int:
    return _HTTP_STATUS.get(outcome.failure or "", 200)


def job_result(outcome: AgentOutcome) -> dict:
    result = {
        "answer": outcome.answer,
        "session_id": outcome.session_id,
        "usage": outcome.usage,
        "timed_out": outcome.timed_out,
    }
    if outcome.has_parsed:
        result["parsed"] = outcome.parsed
    if outcome.unattended_denials:
        result["unattended_denials"] = outcome.unattended_denials
        result["unattended_denied_tool"] = outcome.unattended_denied_tool
    return result


def job_error(outcome: AgentOutcome) -> str:
    from app.worker import kinds

    prefix = {
        TURN_FAILED: kinds.TURN_FAILED_ERROR_PREFIX,
        SCHEMA_VALIDATION_FAILED: kinds.SCHEMA_VALIDATION_ERROR_PREFIX,
        EVALUATOR_UNAVAILABLE: kinds.EVALUATOR_UNAVAILABLE_ERROR_PREFIX,
    }[outcome.failure or ""]
    return f"{prefix}{json.dumps(failure_body(outcome))}"


def job_terms(outcome: AgentOutcome) -> tuple[str, dict | None, str | None]:
    if outcome.failure is None:
        return "done", job_result(outcome), None
    return "failed", None, job_error(outcome)


def mandate_refused_error(exc: Any) -> str:
    from app.worker.kinds import MANDATE_REFUSED_ERROR_PREFIX

    refusal = {"code": exc.code, "message": str(exc), "status": exc.status}
    return f"{MANDATE_REFUSED_ERROR_PREFIX}{json.dumps(refusal)}"
