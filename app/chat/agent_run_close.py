"""Closing an ``agent_runs`` row from its job — the one implementation.

Two callers need it and must agree:

* the worker, at the single terminal seam every ``agent_response`` outcome
  funnels through (``app/worker/runtime.py``);
* the DISPATCH paths, which bind a run to its job in a separate transaction
  from the one that created the job. A job enqueue wakes an idle worker
  immediately, so a short run can be claimed AND finished in the window
  between "job exists" and "run knows its job id" — the worker's close then
  finds no row to close, and the run would sit ``queued`` forever with a
  long-finished job attached to it. :func:`reconcile_run_with_job` closes
  that window by re-checking, once the binding exists, whether the job has
  already reached a terminal state.

Having one implementation is the point: a second copy of "how a job becomes
a run outcome" would drift, and the drift would only ever show up as a
wrong row in someone's run history.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: Worker terminal vocabulary -> ``agent_runs`` status. The two differ
#: deliberately: a job is ``completed`` (it ran to the end) while a run
#: ``succeeded`` (it produced an answer), and later waves add run statuses
#: (``needs_input``, ``expired``) with no job counterpart at all.
RUN_STATUS_FOR_JOB_STATUS = {"completed": "succeeded", "failed": "failed"}

#: ``jobs.status`` (what the table actually stores) -> the worker vocabulary
#: above. ``done`` is the success value; ``completed`` exists only in the
#: public job serialization.
_WORKER_STATUS_FOR_ROW_STATUS = {"done": "completed", "failed": "failed"}


def parse_schema_validation_error(error: str) -> Optional[dict]:
    """The structured body behind a ``schema_validation_failed`` job error.

    ``None`` for any other error, or a malformed payload — the caller then
    keeps the plain message rather than inventing fields.
    """
    from app.worker.kinds import SCHEMA_VALIDATION_ERROR_PREFIX

    idx = error.find(SCHEMA_VALIDATION_ERROR_PREFIX)
    if idx == -1:
        return None
    try:
        payload = json.loads(error[idx + len(SCHEMA_VALIDATION_ERROR_PREFIX) :])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return {
        "session_id": payload.get("session_id"),
        "usage": payload.get("usage") or {},
        "answer": payload.get("raw_answer"),
        "message": payload.get("message"),
    }


def parse_turn_failed_error(error: str) -> Optional[dict]:
    """The structured body behind a ``turn_failed`` job error (an engine
    error with no answer, ``app/worker/kinds.py::TURN_FAILED_ERROR_PREFIX``),
    or ``None`` for any other error or a malformed payload."""
    from app.worker.kinds import TURN_FAILED_ERROR_PREFIX

    idx = error.find(TURN_FAILED_ERROR_PREFIX)
    if idx == -1:
        return None
    try:
        payload = json.loads(error[idx + len(TURN_FAILED_ERROR_PREFIX) :])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return {
        "session_id": payload.get("session_id"),
        "usage": payload.get("usage") or {},
        "code": payload.get("code"),
        "message": payload.get("message"),
    }


def parse_evaluator_unavailable_error(error: str) -> dict | None:
    """The structured body behind an ``evaluator_unavailable`` job error (the answer could
    not be checked because the evaluator itself failed,
    ``app/worker/kinds.py::EVALUATOR_UNAVAILABLE_ERROR_PREFIX``): the finished, PAID
    turn's session, usage and raw answer, or ``None`` for any other error or a malformed
    payload."""
    from app.worker.kinds import EVALUATOR_UNAVAILABLE_ERROR_PREFIX

    idx = error.find(EVALUATOR_UNAVAILABLE_ERROR_PREFIX)
    if idx == -1:
        return None
    try:
        payload = json.loads(error[idx + len(EVALUATOR_UNAVAILABLE_ERROR_PREFIX) :])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return {
        "session_id": payload.get("session_id"),
        "usage": payload.get("usage") or {},
        "answer": payload.get("raw_answer"),
        "message": payload.get("message"),
    }


def measured_cost_usd(agent_id: Optional[str], session_id: Optional[str]) -> Optional[float]:
    """The turn's measured USD cost, or ``None`` if it cannot be measured.

    Cost is an ENRICHMENT of the run row, never a precondition for writing
    it: the lookup runs a query of its own, and a query that fails must not
    be able to stop the close (here) or fail the request that the close sits
    on (the synchronous path in ``app/api/agent_runtime.py``). Both callers
    would otherwise evaluate it OUTSIDE their own guard — Python builds a
    keyword argument before entering the function meant to swallow it.

    Priced per ``llm_usage`` row at the model each call actually used;
    pricing summed tokens at the agent's CURRENT model would reprice a
    finished run whenever its owner edits the agent.
    """
    if not agent_id or not session_id:
        return None
    try:
        from app.chat.agent_usage import cost_usd_for_session

        return cost_usd_for_session(agent_id, session_id)
    except Exception:
        logger.warning("could not price agent run for session %s (non-fatal)", session_id, exc_info=True)
        return None


def close_run_with_outcome_fallback(close: Callable[..., Any], *args: Any, outcome: Any = None, **kwargs: Any) -> Any:
    """Close a run, and never let its OUTCOME be the reason it stays open.

    The outcome is the one column written from a model's output, and a value the
    JSON column cannot take (Postgres rejects a NUL inside a string) fails the
    whole UPDATE — and with it the terminal status, leaving a FINISHED run
    parked non-terminal forever. A failed close that carried an outcome is
    therefore retried once without it: the run is terminal, and its answer is
    still in the summary and the session.
    """
    try:
        return close(*args, outcome=outcome, **kwargs)
    except Exception:
        if outcome is None:
            raise
        logger.warning("could not store an outcome while closing an agent run; closing it without", exc_info=True)
        return close(*args, outcome=None, **kwargs)


def close_agent_run_for_job(
    job: dict, status: str, *, result: Optional[dict] = None, error: Optional[str] = None
) -> None:
    """Close the ``agent_runs`` row for a terminal ``agent_response`` job.

    Gated on the kind (wrong kind -> no-op) and best-effort throughout:
    ``agent_runs`` is Postgres-only (A3 ratchet) so the factory raises on a
    DuckDB-backed instance, and bookkeeping must never be able to
    un-finalize a job whose outcome is already durably persisted.

    ``result`` is the handler's own return value (``{answer, session_id,
    usage, timed_out}``, plus ``parsed`` when ``response_format`` was
    requested and validated) rather than something re-read from the job
    row: at the worker's success site it is in hand, and the local ``job``
    dict predates ``complete()`` merging it into ``payload_json``.
    ``result["parsed"]``, when present, is what lands in
    ``agent_runs.outcome_json`` — the durable state a LATER scheduled run
    of the same agent can read back.
    """
    if job.get("kind") != "agent_response":
        return
    run_status = RUN_STATUS_FOR_JOB_STATUS.get(status)
    if run_status is None:
        return
    try:
        from app.chat.agent_start_deadline import START_DEADLINE_ERROR_CODE, parse_start_deadline_error
        from src.agent_runs import summarize_answer
        from src.repositories import agent_runs_repo

        result = result or {}
        error_code = "job_failed" if run_status == "failed" else None
        error_message = (error or job.get("error") or None) if run_status == "failed" else None

        # A schema-validation failure is the one failure that still holds a
        # finished, PAID turn: its body carries the session, the usage and
        # the raw answer. Passing only `str(exc)` through would file the
        # most expensive run shape as the emptiest one.
        if run_status == "failed" and (error or job.get("error")):
            parsed = parse_schema_validation_error(str(error or job.get("error")))
            unavailable = (
                None if parsed is not None else parse_evaluator_unavailable_error(str(error or job.get("error")))
            )
            not_started = parse_start_deadline_error(str(error or job.get("error")))
            if not_started is not None:
                result = {"session_id": not_started.get("session_id"), **result}
                error_code = START_DEADLINE_ERROR_CODE
                error_message = str(not_started.get("message") or START_DEADLINE_ERROR_CODE)
            elif parsed is not None:
                result = {**parsed, **result}
                error_code = "schema_validation_failed"
                error_message = str(parsed.get("message") or error or job.get("error"))
            elif unavailable is not None:
                # The answer could not be CHECKED (the evaluator itself failed): the run failed for
                # that, and the finished, paid turn's session, usage and answer ride along.
                result = {**unavailable, **result}
                error_code = "evaluator_unavailable"
                error_message = str(unavailable.get("message") or error or job.get("error"))
            else:
                # The job's turn ended on an engine error with no answer
                # (`TURN_FAILED_ERROR_PREFIX`): the error's own kind and the
                # session/usage the turn spent, not a generic `job_failed`.
                failed_turn = parse_turn_failed_error(str(error or job.get("error")))
                if failed_turn is not None:
                    result = {**failed_turn, **result}
                    error_code = str(failed_turn.get("code") or "turn_failed")
                    error_message = str(failed_turn.get("message") or error_code)

        usage = result.get("usage") or {}
        session_id = result.get("session_id") or result.get("chat_id")
        repo = agent_runs_repo()

        # A `timed_out` result does NOT mean the turn finished: the job
        # bounds one WAIT leg and the turn keeps generating server-side on
        # `session_id`. Closing it `succeeded` would file a still-running
        # turn as finished, usually with an empty answer.
        #
        # It is still TERMINAL for the run, though, and that is the part
        # worth being exact about. Nothing enqueues another leg on its own
        # — `app/worker/kinds.py` leaves "re-poll or enqueue another
        # continue leg" to the caller — so a run parked `running` here has
        # no guaranteed future writer and would sit in-progress forever.
        # `failed` is what this row actually knows: the execution's bounded
        # wait ended without an answer reaching it. It does not claim the
        # model failed, which is why the session id and the tokens already
        # spent ride along — the chat stays reachable from the run.
        if run_status == "succeeded" and result.get("timed_out") and not result.get("answer"):
            run_status = "failed"
            error_code = "wait_exhausted"
            error_message = (
                "the bounded wait for this run ended before an answer arrived; "
                "the turn may have continued server-side — open the session to check"
            )

        # A turn that ended on an `error` frame with no answer (the engine
        # refused it, the runner crashed, a budget cap) still COMPLETES its
        # job — the wait itself ended normally — but nothing succeeded: an
        # unattended run's owner reads this row, not the transcript, so an
        # empty `succeeded` would hide the failure entirely.
        turn_error = result.get("error")
        if run_status == "succeeded" and isinstance(turn_error, dict) and not result.get("answer"):
            run_status = "failed"
            error_code = str(turn_error.get("kind") or "turn_failed")
            error_message = str(turn_error.get("message") or error_code)

        # V1b Task 7 / C13 follow-up: `_run_agent_response`
        # (app/worker/kinds.py) already validated the final answer against
        # `payload_json["response_format"]` and, on success, folded the
        # parsed object into its OWN result as `result["parsed"]` — this
        # reads that back rather than calling `validate()` a second time,
        # since the background handler is the only place the final answer
        # is known and it already did the work. A schema-validation FAILURE
        # never reaches this function with a `"parsed"` key at all (the
        # handler raised instead of returning one — see the
        # `parse_schema_validation_error` branch above, which recovers
        # `session_id`/`usage`/`answer` but never a validated `parsed`
        # shape), so `result.get("parsed")` is already `None` there. Gating
        # on `run_status == "succeeded"` makes that explicit rather than
        # relying on it as an accident of control flow. It sits AFTER the
        # failure reclassifications above (a wait_exhausted or turn-error
        # run is `failed` and must not carry an outcome) but BEFORE the
        # unattended-denial demotion below: `needs_attention` flags a run
        # that COMPLETED with an answer, and that validated answer is real.
        # A validated JSON `null` answer arrives as `parsed=None` and, like
        # an absent outcome, records nothing (documented in
        # docs/api-reference.md).
        outcome = result.get("parsed") if run_status == "succeeded" else None

        # A still-`succeeded` run whose turn auto-denied a tool call nobody
        # was there to approve is flagged rather than closed clean — see
        # `src.agent_runs.unattended_denial_outcome`. Never touches a run
        # already `failed`: that status already has the owner's attention,
        # and demoting it here would overwrite the real failure reason.
        from src.agent_runs import failure_attention_reason, unattended_denial_outcome, unattended_denied_tool
        from src.source_access import session_audience

        run_status, attention_reason = unattended_denial_outcome(result, run_status)
        if run_status == "failed":
            attention_reason = failure_attention_reason(error_code)
        attention_tool = unattended_denied_tool(result, run_status)

        cost = measured_cost_usd((job.get("payload_json") or {}).get("agent_id"), session_id)
        private = session_audience.is_private(session_id)
        closed = close_run_with_outcome_fallback(
            repo.close_by_job_id,
            job["id"],
            run_status,
            summary=None if private else summarize_answer(result.get("answer")),
            session_id=session_id,
            outcome=None if private else outcome,
            attention_reason=attention_reason,
            attention_tool=attention_tool,
            error_code=error_code,
            error_message=error_message,
            tokens_input=usage.get("input"),
            tokens_output=usage.get("output"),
            tokens_cache_read=usage.get("cache_read"),
            tokens_cache_creation=usage.get("cache_creation"),
            cost_usd=cost,
        )
        # A run that closed INTO asking its owner is the one moment nobody is
        # watching: tell them once, the first time this schedule needs them
        # (`app.services.agent_attention_notify`). Only on the call that
        # actually closed the row, so a repeated close cannot notify twice.
        from src.agent_runs import ATTENTION_STATUSES

        if closed and run_status in ATTENTION_STATUSES:
            from app.services.agent_attention_notify import notify_for_job

            notify_for_job(job["id"])
        elif closed and run_status == "succeeded":
            from app.services.agent_attention_notify import resolve_after_success

            resolve_after_success(job["id"])
    except Exception:
        logger.warning("could not close agent_runs row for job %s (non-fatal)", job.get("id"), exc_info=True)


def reconcile_run_with_job(job_id: str) -> None:
    """Close a just-bound run whose job has ALREADY finished.

    The dispatch paths create the job and the run in separate transactions,
    and `jobs.enqueue` wakes an idle worker at once — so a short job can be
    claimed and completed before its run row knows the job id. The worker's
    own close then found nothing, leaving a `queued` run attached to a
    finished job, with no later path able to repair it.

    Safe to call unconditionally: a still-queued job is left alone, a
    running one only has its run moved `queued` -> `running` (the same
    window, one step earlier: the worker's own `mark_running_by_job_id`
    fired before the binding existed and found nothing), and `close_run` is
    itself guarded on the row being non-terminal, so racing the worker's
    close cannot double-write.
    """
    try:
        from src.repositories import jobs_repo

        job = jobs_repo().get(job_id)
        if job is None:
            return
        job_status = str(job.get("status") or "")
        worker_status = _WORKER_STATUS_FOR_ROW_STATUS.get(job_status)
        if worker_status is None:
            # Still queued, or running. A job ALREADY running was claimed
            # before the binding existed, so the worker's own
            # `mark_running_by_job_id` found no row to move — the run would
            # sit `queued` for its whole execution and then jump straight to
            # a terminal status, with nothing revisiting it in between. The
            # repository call is guarded on the row still being `queued`, so
            # racing the worker cannot move a run backwards.
            if job_status == "running":
                from src.repositories import agent_runs_repo

                agent_runs_repo().mark_running_by_job_id(job_id)
            return  # the worker will close it
        result = (job.get("payload_json") or {}).get("result")
        close_agent_run_for_job(job, worker_status, result=result, error=job.get("error"))
    except Exception:
        logger.warning("could not reconcile agent_runs row for job %s (non-fatal)", job_id, exc_info=True)
