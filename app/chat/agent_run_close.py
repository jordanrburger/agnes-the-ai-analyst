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


def close_agent_run_for_job(
    job: dict, status: str, *, result: Optional[dict] = None, error: Optional[str] = None
) -> None:
    """Close the ``agent_runs`` row for a terminal ``agent_response`` job.

    Gated on the kind (wrong kind -> no-op) and best-effort throughout:
    ``agent_runs`` is Postgres-only (A3 ratchet) so the factory raises on a
    DuckDB-backed instance, and bookkeeping must never be able to
    un-finalize a job whose outcome is already durably persisted.

    ``result`` is the handler's own return value (``{answer, session_id,
    usage, timed_out}``) rather than something re-read from the job row: at
    the worker's success site it is in hand, and the local ``job`` dict
    predates ``complete()`` merging it into ``payload_json``.
    """
    if job.get("kind") != "agent_response":
        return
    run_status = RUN_STATUS_FOR_JOB_STATUS.get(status)
    if run_status is None:
        return
    try:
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
            if parsed is not None:
                result = {**parsed, **result}
                error_code = "schema_validation_failed"
                error_message = str(parsed.get("message") or error or job.get("error"))

        usage = result.get("usage") or {}
        session_id = result.get("session_id") or result.get("chat_id")
        repo = agent_runs_repo()

        # A `timed_out` result does NOT mean the turn finished: the job
        # bounds one WAIT leg and the turn keeps generating server-side.
        # Closing it `succeeded` would file a still-running turn as
        # finished, usually with an empty answer, and make the row terminal
        # so the continuation leg could never close it truthfully.
        if run_status == "succeeded" and result.get("timed_out") and not result.get("answer"):
            row = repo.get_by_job_id(job["id"])
            if row is not None:
                repo.close_run(
                    row["id"],
                    "running",
                    session_id=session_id,
                    tokens_input=usage.get("input"),
                    tokens_output=usage.get("output"),
                    tokens_cache_read=usage.get("cache_read"),
                    tokens_cache_creation=usage.get("cache_creation"),
                )
            return

        cost = None
        agent_id = (job.get("payload_json") or {}).get("agent_id")
        if agent_id and session_id:
            # Priced per `llm_usage` row at the model each call actually
            # used; pricing summed tokens at the agent's CURRENT model would
            # reprice a finished run whenever its owner edits the agent.
            from app.chat.agent_usage import cost_usd_for_session

            cost = cost_usd_for_session(agent_id, session_id)
        repo.close_by_job_id(
            job["id"],
            run_status,
            summary=summarize_answer(result.get("answer")),
            session_id=session_id,
            error_code=error_code,
            error_message=error_message,
            tokens_input=usage.get("input"),
            tokens_output=usage.get("output"),
            tokens_cache_read=usage.get("cache_read"),
            tokens_cache_creation=usage.get("cache_creation"),
            cost_usd=cost,
        )
    except Exception:
        logger.warning("could not close agent_runs row for job %s (non-fatal)", job.get("id"), exc_info=True)


def reconcile_run_with_job(job_id: str) -> None:
    """Close a just-bound run whose job has ALREADY finished.

    The dispatch paths create the job and the run in separate transactions,
    and `jobs.enqueue` wakes an idle worker at once — so a short job can be
    claimed and completed before its run row knows the job id. The worker's
    own close then found nothing, leaving a `queued` run attached to a
    finished job, with no later path able to repair it.

    Safe to call unconditionally: for a job still queued or running this is
    a no-op, and `close_run` is itself guarded on the row being non-terminal,
    so racing the worker's close cannot double-write.
    """
    try:
        from src.repositories import jobs_repo

        job = jobs_repo().get(job_id)
        if job is None:
            return
        worker_status = _WORKER_STATUS_FOR_ROW_STATUS.get(str(job.get("status") or ""))
        if worker_status is None:
            return  # still queued/running — the worker will close it
        result = (job.get("payload_json") or {}).get("result")
        close_agent_run_for_job(job, worker_status, result=result, error=job.get("error"))
    except Exception:
        logger.warning("could not reconcile agent_runs row for job %s (non-fatal)", job_id, exc_info=True)
