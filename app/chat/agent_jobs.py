from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from app.chat import agent_job_turns
from src.agent_runs import completion_verified as is_verified_completion
from src.agent_runs import turn_review
from src.repositories.agent_job_protocol_pg import (
    DURABLE_AGENT_JOB_KIND,
    NOT_STARTED,
    SETTLED_TURN_KINDS,
    TERMINAL,
    TURN_ERROR,
    TURN_FINAL,
)

logger = logging.getLogger(__name__)

DURABLE_RUNS_SWITCH = "agent_job_durable_runs"
SWEEP_BATCH = 50
STUCK_OUTCOME_GRACE = timedelta(seconds=60)
WAIT_REREAD_S = 2.0

_WORKER_STATUS = {"done": "completed", "failed": "failed"}


def job_channel(job_id: str) -> str:
    return f"agent-job:{job_id}"


def durable_runs_enabled(config: Any = None) -> bool:
    try:
        from app.chat.copilot_policy import selected_copilot
        from app.switches import switch_value

        if not switch_value(DURABLE_RUNS_SWITCH) and not selected_copilot(config):
            return False
        from src.repositories import use_pg

        if not use_pg():
            return False
        from src.artifacts.watches import agent_runs_available

        return agent_runs_available()
    except Exception:
        logger.warning("agent jobs: could not resolve the durable-runs switch; using the legacy path", exc_info=True)
        return False


def protocol() -> Any:
    from src.repositories import agent_job_protocol_repo

    return agent_job_protocol_repo()


def _jobs() -> Any:
    from src.repositories import jobs_repo

    return jobs_repo()


def create_job(payload: dict, **kwargs: Any) -> dict[str, Any] | None:
    from app.worker.registry import DEFAULT_JOB_MAX_ATTEMPTS

    return protocol().create(DURABLE_AGENT_JOB_KIND, payload, max_attempts=DEFAULT_JOB_MAX_ATTEMPTS, **kwargs)


LEGACY_AGENT_JOB_KIND = "agent_response"


def create_legacy_job(payload: dict, **kwargs: Any) -> dict[str, Any] | None:
    from app.worker.registry import job_max_attempts

    return protocol().create(
        LEGACY_AGENT_JOB_KIND,
        payload,
        max_attempts=job_max_attempts(LEGACY_AGENT_JOB_KIND, payload),
        bind=False,
        **kwargs,
    )


def deliveries_for(job: Mapping[str, Any], status: str) -> list[dict[str, Any]]:
    worker_status = _WORKER_STATUS.get(status)
    if worker_status is None:
        return []
    deliveries: list[dict[str, Any]] = []
    agent_id = (job.get("payload_json") or {}).get("agent_id")
    if agent_id:
        from app.chat.webhook_delivery import job_event_deliveries

        deliveries.extend(job_event_deliveries(agent_id=agent_id, job_id=job["id"], status=worker_status))
    from app.artifacts.watch_delivery import relay_destination

    relay = relay_destination(dict(job), worker_status)
    if relay is not None:
        deliveries.append(relay)
    from app.chat.copilot_background_runs import delivery_for

    background = delivery_for(job["id"])
    if background is not None:
        deliveries.append(background)
    return deliveries


def after_terminal(job_id: str) -> None:
    agent_job_turns.admission.release(job_id)
    try:
        from app.chat.copilot_background_runs import wake_result_delivery

        wake_result_delivery(job_id)
    except Exception:
        logger.warning("agent job %s: background delivery wakeup failed (non-fatal)", job_id, exc_info=True)
    try:
        from app.services.agent_attention_notify import notify_for_job

        notify_for_job(job_id)
    except Exception:
        logger.warning("agent job %s: attention notify failed (non-fatal)", job_id, exc_info=True)
    try:
        from app.services.agent_attention_notify import resolve_after_success

        resolve_after_success(job_id)
    except Exception:
        logger.warning("agent job %s: resolving attention failed (non-fatal)", job_id, exc_info=True)
    try:
        from src.repositories import use_pg

        if use_pg():
            from src.agent_tasks.commands import settle_for_job

            settle_for_job(job_id)
    except Exception:
        logger.warning("agent job %s: settling its task failed (non-fatal)", job_id, exc_info=True)
    try:
        from app.coordination.factory import coordination

        coordination().publish(job_channel(job_id), "terminal")
    except Exception:
        logger.warning("agent job %s: terminal publish failed (non-fatal)", job_id, exc_info=True)


def _run_terms(job: Mapping[str, Any], status: str, *, result: dict | None, error: str | None) -> tuple[Any, Any]:
    from app.chat.agent_run_close import run_close_terms

    try:
        terms = run_close_terms(dict(job), _WORKER_STATUS[status], result=result, error=error)
    except Exception:
        logger.warning("agent job %s: could not build the run close (non-fatal)", job.get("id"), exc_info=True)
        terms = None
    return terms if terms is not None else (None, None)


def without_run_report(job: Mapping[str, Any], result: dict | None) -> dict | None:
    if not result or (job.get("payload_json") or {}).get("origin") != "schedule":
        return result
    answer = result.get("answer")
    if not isinstance(answer, str):
        return result
    from app.chat.sources import strip_run_report_block

    return {**result, "answer": strip_run_report_block(answer)}


def finalize_job(
    job: Mapping[str, Any],
    generation: int | None,
    status: str,
    *,
    result: dict | None = None,
    error: str | None = None,
    lease_token: str | None = None,
    completion_verified: bool = False,
) -> bool:
    run_status, run_fields = _run_terms(job, status, result=result, error=error)
    if completion_verified:
        run_fields = {**(run_fields or {}), "completion_verified": True}
    won = protocol().finalize(
        job["id"],
        generation,
        status,
        result=without_run_report(job, result),
        error=error,
        run_status=run_status,
        run_fields=run_fields,
        deliveries_for=lambda final_status: deliveries_for(job, final_status),
        lease_token=lease_token,
    )
    if won:
        after_terminal(job["id"])
    return won


def resolve_job(
    job_id: str, *, generation: int | None = None, require_expired: bool = False, settle_retry: bool = True
) -> bool:
    job = _jobs().get(job_id) or {"id": job_id}
    decision = protocol().resolve(
        job_id,
        generation=generation,
        require_expired=require_expired,
        deliveries_for=lambda status: deliveries_for(job, status),
        only_without_outcome=True,
    )
    if decision is None:
        return False
    if decision.get("has_outcome"):
        return settle_retry and settle_from_outcome(job_id, generation, settle_retry=False)
    after_terminal(job_id)
    return True


def reconcile_job(job_id: str) -> bool:
    job = _jobs().get(job_id) or {"id": job_id}
    if not protocol().reconcile_terminal(job_id, deliveries_for=lambda status: deliveries_for(job, status)):
        return False
    after_terminal(job_id)
    return True


def holds_claim(job_id: str, lease_token: str) -> bool:
    job = _jobs().get(job_id)
    return job is not None and job.get("status") == "running" and job.get("lease_token") == lease_token


def fail_agent_run(job_id: str, worker_id: str, lease_token: str, error: str) -> bool:
    repo = protocol()
    binding = repo.get_binding(job_id)
    if binding is None:
        return bool(_jobs().fail(job_id, worker_id, lease_token, error, retry_in_seconds=None))
    if binding["state"] == TERMINAL:
        return False
    if binding["state"] == NOT_STARTED:
        job = _jobs().get(job_id) or {"id": job_id}
        return finalize_job(job, None, "failed", error=error, lease_token=lease_token)
    if not holds_claim(job_id, lease_token):
        return False
    return settle_from_outcome(job_id, int(binding["generation"]))


def _run_result_from_outcome(binding: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    failed = row["kind"] == TURN_ERROR
    kind = row.get("error_kind") or "turn_failed"
    return {
        "chat_id": binding["chat_id"],
        "answer": None if failed else (row.get("answer") or ""),
        "timed_out": False,
        "error": {"kind": kind, "message": row.get("error_message") or kind} if failed else None,
        "unattended_denials": row.get("unattended_denials"),
        "unattended_denied_tool": row.get("unattended_denied_tool"),
        "review": None if failed else turn_review(binding["chat_id"], binding["turn_id"]),
    }


def settle_from_outcome(
    job_id: str, generation: int | None = None, *, settle_retry: bool = True, completion_verified: bool = False
) -> bool:
    repo = protocol()
    binding = repo.get_binding(job_id)
    if binding is None or binding["state"] == TERMINAL:
        return False
    if generation is not None and int(binding["generation"]) != int(generation):
        return False
    current = int(binding["generation"])
    row = None
    if binding.get("chat_id") and binding.get("turn_id"):
        row = repo.get_turn_outcome(binding["chat_id"], binding["turn_id"])
    if row is None or row.get("job_id") != job_id or row["kind"] not in SETTLED_TURN_KINDS:
        return resolve_job(job_id, generation=current, settle_retry=settle_retry)
    job = _jobs().get(job_id)
    if job is None:
        return False
    payload = job.get("payload_json") or {}
    run_result = _run_result_from_outcome(binding, row)
    from app.chat import agent_outcome, agent_usage
    from app.worker.kinds import _flush_usage_accumulator

    _flush_usage_accumulator()
    usage = agent_usage.usage_for_session(payload.get("agent_id"), binding["chat_id"])
    response_format = payload.get("response_format")
    check = (
        agent_outcome.check_answer(run_result["answer"], response_format)
        if row["kind"] == TURN_FINAL and agent_outcome.needs_check(run_result, response_format)
        else None
    )
    status, result, error = agent_outcome.job_terms(agent_outcome.classify(run_result, usage, response_format, check))
    return finalize_job(job, current, status, result=result, error=error, completion_verified=completion_verified)


async def process_envelope(envelope: agent_job_turns.TurnEnvelope) -> None:
    try:
        await asyncio.to_thread(
            settle_from_outcome,
            envelope.job_id,
            envelope.generation,
            completion_verified=is_verified_completion(envelope.completion),
        )
    finally:
        agent_job_turns.admission.release(envelope.job_id)


def sweep(payload: dict | None = None) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    repo = protocol()
    counts = {"resolved": 0, "settled": 0, "reconciled": 0, "errors": 0}
    for row in repo.list_expired(SWEEP_BATCH):
        try:
            outcome = None
            if row.get("chat_id") and row.get("turn_id"):
                outcome = repo.get_turn_outcome(row["chat_id"], row["turn_id"])
            if outcome is not None and outcome.get("job_id") == row["job_id"] and outcome["kind"] in SETTLED_TURN_KINDS:
                if settle_from_outcome(row["job_id"], int(row["generation"])):
                    counts["settled"] += 1
                continue
            if resolve_job(row["job_id"], generation=int(row["generation"]), require_expired=True):
                counts["resolved"] += 1
        except Exception:
            logger.warning("agent-job-sweep: resolving %s failed", row.get("job_id"), exc_info=True)
            counts["errors"] += 1
    for row in repo.list_stuck_with_outcome(STUCK_OUTCOME_GRACE, SWEEP_BATCH):
        try:
            if settle_from_outcome(row["job_id"], int(row["generation"])):
                counts["settled"] += 1
        except Exception:
            logger.warning("agent-job-sweep: settling %s failed", row.get("job_id"), exc_info=True)
            counts["errors"] += 1
    for row in repo.list_terminal_jobs_with_open_bindings(SWEEP_BATCH):
        try:
            if reconcile_job(row["job_id"]):
                counts["reconciled"] += 1
        except Exception:
            logger.warning("agent-job-sweep: reconciling %s failed", row.get("job_id"), exc_info=True)
            counts["errors"] += 1
    try:
        from src.repositories import agent_pauses_repo

        counts["paused_flagged"] = int(agent_pauses_repo().flag_runs_of_paused_agents())
        from app.chat.agent_run_cancel import stop_turns_of_paused_agents

        counts["paused_turns_stopped"] = stop_turns_of_paused_agents()
    except Exception:
        logger.warning("agent-job-sweep: flagging runs of paused agents failed", exc_info=True)
        counts["errors"] += 1
    try:
        from app.chat.agent_run_cancel import retry_unconfirmed

        cancels = retry_unconfirmed()
    except Exception:
        logger.warning("agent-job-sweep: retrying unconfirmed cancels failed", exc_info=True)
        cancels = {"status": "error"}
    return {"status": "ok", **counts, "cancels": cancels}


async def wait_for_terminal(job_id: str, deadline: float) -> dict[str, Any] | None:
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()

    def _on_message(_message: str) -> None:
        loop.call_soon_threadsafe(wake.set)

    unsubscribe = None
    try:
        try:
            from app.coordination.factory import coordination

            unsubscribe = coordination().subscribe(job_channel(job_id), _on_message)
        except Exception:
            logger.warning("agent job %s: could not subscribe; polling only", job_id, exc_info=True)
        while True:
            wake.clear()
            job = await asyncio.to_thread(_jobs().get, job_id)
            if job is not None and job.get("status") in ("done", "failed"):
                return job
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                await asyncio.wait_for(wake.wait(), timeout=min(remaining, WAIT_REREAD_S))
            except TimeoutError:
                pass
    finally:
        if unsubscribe is not None:
            try:
                unsubscribe()
            except Exception:
                logger.warning("agent job %s: unsubscribe failed", job_id, exc_info=True)
