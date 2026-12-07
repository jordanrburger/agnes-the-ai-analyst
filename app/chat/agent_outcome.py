from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

TURN_FAILED = "turn_failed"
SCHEMA_VALIDATION_FAILED = "schema_validation_failed"
EVALUATOR_UNAVAILABLE = "evaluator_unavailable"
BUDGET_EXHAUSTED = "budget_exhausted"

_HTTP_STATUS = {TURN_FAILED: 502, EVALUATOR_UNAVAILABLE: 503, SCHEMA_VALIDATION_FAILED: 422}
SENDER_LIMIT_MESSAGES = {
    "daily_budget_exhausted": "the daily spend cap was reached; the prompt was not sent",
    "max_session_tokens_exhausted": "the conversation's token budget was reached; the prompt was not sent",
    "rate_limit_exceeded": "the hourly message rate limit was reached; the prompt was not sent",
}
_HTTP_STATUS_BY_TURN_FAILED_CODE = {
    BUDGET_EXHAUSTED: 429,
    **dict.fromkeys(SENDER_LIMIT_MESSAGES, 429),
    "agent_deleting": 409,
    "agent_deleted": 409,
}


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
    review: Any = None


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
        "review": run_result.get("review"),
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


def turn_failed_status(code: str | None) -> int:
    return _HTTP_STATUS_BY_TURN_FAILED_CODE.get(code or "", _HTTP_STATUS[TURN_FAILED])


def http_status(outcome: AgentOutcome) -> int:
    if outcome.failure == TURN_FAILED:
        return turn_failed_status(outcome.code)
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
    if outcome.review is not None:
        result["review"] = outcome.review
    return result


def job_error(outcome: AgentOutcome) -> str:
    from app.worker import kinds

    prefix = {
        TURN_FAILED: kinds.TURN_FAILED_ERROR_PREFIX,
        SCHEMA_VALIDATION_FAILED: kinds.SCHEMA_VALIDATION_ERROR_PREFIX,
        EVALUATOR_UNAVAILABLE: kinds.EVALUATOR_UNAVAILABLE_ERROR_PREFIX,
    }[outcome.failure or ""]
    body = failure_body(outcome)
    if outcome.unattended_denials:
        body["unattended_denials"] = outcome.unattended_denials
        body["unattended_denied_tool"] = outcome.unattended_denied_tool
    return f"{prefix}{json.dumps(body)}"


def sender_limit_error(reason: str, session_id: str) -> str:
    outcome = AgentOutcome(
        failure=TURN_FAILED,
        session_id=session_id,
        usage={},
        answer=None,
        code=reason,
        message=SENDER_LIMIT_MESSAGES[reason],
    )
    return job_error(outcome)


def job_terms(outcome: AgentOutcome) -> tuple[str, dict | None, str | None]:
    if outcome.failure is None:
        return "done", job_result(outcome), None
    return "failed", None, job_error(outcome)


def mandate_refused_error(exc: Any) -> str:
    from app.worker.kinds import MANDATE_REFUSED_ERROR_PREFIX

    refusal = {"code": exc.code, "message": str(exc), "status": exc.status}
    return f"{MANDATE_REFUSED_ERROR_PREFIX}{json.dumps(refusal)}"


RUN_CANCELLED = "run_cancelled"
SESSION_PURGED = "session_purged"
ACCOUNT_EMAIL_CHANGED = "account_email_changed"
ACCOUNT_MERGED = "account_merged"
CANCELLED_ERROR_CODES = (RUN_CANCELLED, SESSION_PURGED, ACCOUNT_EMAIL_CHANGED, ACCOUNT_MERGED)
_CANCEL_MESSAGES = {
    RUN_CANCELLED: "the run was cancelled before it finished",
    SESSION_PURGED: "the run's conversation was deleted before the run finished",
    ACCOUNT_EMAIL_CHANGED: "the run was stopped because the account's email changed; the conversation is kept",
    ACCOUNT_MERGED: "the run was stopped because this account was merged into another; the conversation is kept",
}


class AgentRunResult(dict):
    def __init__(self, result: dict, *, completion: str | None = None) -> None:
        super().__init__(result)
        self.completion = completion


class AgentRunFailed(RuntimeError):
    def __init__(self, error: str, *, answer: Any = None, completion: str | None = None) -> None:
        super().__init__(error)
        self.answer = answer
        self.completion = completion


def cancel_code_for(cancel_requested_by: str | None) -> str:
    from src.repositories.agent_runs_pg import (
        ACCOUNT_EMAIL_CHANGE_CANCELLER,
        MERGE_CANCELLER,
        SESSION_PURGE_CANCELLER,
    )

    codes = {
        SESSION_PURGE_CANCELLER: SESSION_PURGED,
        ACCOUNT_EMAIL_CHANGE_CANCELLER: ACCOUNT_EMAIL_CHANGED,
        MERGE_CANCELLER: ACCOUNT_MERGED,
    }
    return codes.get(cancel_requested_by or "", RUN_CANCELLED)


def cancel_message(code: str) -> str:
    return _CANCEL_MESSAGES.get(code, _CANCEL_MESSAGES[RUN_CANCELLED])


def first_answer(*candidates: Any) -> Any:
    for candidate in candidates:
        if candidate is not None and candidate != "":
            return candidate
    return None


def cancelled_terms(
    *,
    session_id: str | None,
    usage: dict | None,
    answer: Any,
    previous_error: str | None = None,
    previous_result: Any = None,
    code: str = RUN_CANCELLED,
) -> tuple[str, dict]:
    body = {
        "code": code,
        "message": cancel_message(code),
        "session_id": session_id,
        "usage": usage or {},
        "partial_answer": answer,
        "previous_error": previous_error,
    }
    error = f"{code}: {json.dumps(body, default=str)}"
    if isinstance(previous_result, dict):
        result = dict(previous_result)
    elif previous_result is None:
        result = {}
    else:
        result = {"value": previous_result}
    result["partial_answer"] = answer
    result["partial"] = True
    return error, result


def parse_cancelled_error(error: str | None) -> dict | None:
    if not error:
        return None
    for code in CANCELLED_ERROR_CODES:
        prefix = f"{code}: "
        if not error.startswith(prefix):
            continue
        try:
            body = json.loads(error[len(prefix) :])
        except (TypeError, ValueError):
            body = None
        if isinstance(body, dict):
            return body
        return {"code": code, "message": cancel_message(code)}
    return None


def cancelled_response_body(parsed: dict) -> dict:
    code = str(parsed.get("code") or RUN_CANCELLED)
    return {
        "code": code,
        "message": parsed.get("message") or cancel_message(code),
        "session_id": parsed.get("session_id"),
        "usage": parsed.get("usage") or {},
        "partial_answer": parsed.get("partial_answer"),
    }
