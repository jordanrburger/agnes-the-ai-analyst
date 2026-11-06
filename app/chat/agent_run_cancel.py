from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Mapping
from typing import Any

from src.agent_runs import completion_verified
from src.repositories.agent_runs_pg import (
    CANCEL_MISSING,
    CANCEL_REQUESTED,
    CANCEL_STOPPED,
    CHAT_TRIGGER_KIND,
    LEGACY_AGENT_JOB_KIND,
)

logger = logging.getLogger(__name__)

SWEEP_BATCH = 50
TARGETED_SIGNAL_ATTEMPTS = 3
SIGNAL_TIMEOUT_S = 30
DEFAULT_TEARDOWN_DEADLINE_SECONDS = 20

SIGNAL_DELIVERED = "delivered"
SIGNAL_FORWARDED = "forwarded"
SIGNAL_NOT_RUNNING_HERE = "not_running_here"
SIGNAL_PENDING_RETRY = "pending_retry"

CANCEL_CHAT_RUN = "chat_run"
CHAT_STOP_REQUESTED = "requested"

CONTROL_CANCEL = "cancel"
CONTROL_CANCEL_TEARDOWN = "cancel_teardown"

_WORKER_STATUS = {"done": "completed", "failed": "failed"}


def enabled(config: Any = None) -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_run_cancel"))


def existing_copilot_run(run_id: str) -> bool:
    from sqlalchemy.exc import SQLAlchemyError

    from src.repositories import copilot_background_runs_repo, use_pg
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused
    from src.source_access.session_audience import may_read_repository

    if not use_pg():
        return False
    try:
        repo = copilot_background_runs_repo()
        binding = repo.get_for_run(run_id)
        if binding is None or not may_read_repository(binding["parent_session_id"], binding["actor_user_id"]):
            return False
        repo.validate_result_parent(binding)
    except BackgroundRunRefused:
        return False
    except (SQLAlchemyError, RuntimeError):
        logger.warning("Existing background cancellation authority is unavailable", exc_info=True)
        return False
    return True


def existing_copilot_runs(rows: list[dict[str, Any]]) -> frozenset[str]:
    from sqlalchemy.exc import SQLAlchemyError

    from src.repositories import copilot_background_runs_repo, use_pg

    if not use_pg():
        return frozenset()
    run_ids = tuple(
        dict.fromkeys(
            row["id"]
            for row in rows
            if row.get("id")
            and row.get("status") in {"queued", "running"}
            and row.get("trigger_kind") != "chat"
            and row.get("cancel_requested_at") is None
        )
    )
    if not run_ids:
        return frozenset()
    try:
        return copilot_background_runs_repo().existing_result_run_ids(run_ids)
    except (SQLAlchemyError, RuntimeError):
        logger.warning("Existing background cancellation display is unavailable", exc_info=True)
        return frozenset()


def teardown_deadline_seconds() -> float:
    from app.instance_config import get_value

    raw = get_value("agents", "agent_run_cancel_teardown_deadline_seconds", default=DEFAULT_TEARDOWN_DEADLINE_SECONDS)
    if raw is None or isinstance(raw, bool):
        return float(DEFAULT_TEARDOWN_DEADLINE_SECONDS)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(DEFAULT_TEARDOWN_DEADLINE_SECONDS)
    return value if value > 0 else float(DEFAULT_TEARDOWN_DEADLINE_SECONDS)


def _runs() -> Any:
    from src.repositories import agent_runs_repo

    return agent_runs_repo()


def _use_pg() -> bool:
    try:
        from src.repositories import use_pg

        return bool(use_pg())
    except Exception:
        logger.warning("agent run cancel: could not tell the app-state backend", exc_info=True)
        return False


def legacy_core_applies(job: Mapping[str, Any]) -> bool:
    return job.get("kind") == LEGACY_AGENT_JOB_KIND and _use_pg()


def _run_terms(job: Mapping[str, Any], status: str, result: Any, error: str | None) -> Any:
    from app.chat.agent_run_close import run_close_terms

    try:
        return run_close_terms(dict(job), _WORKER_STATUS[status], result=result, error=error)
    except Exception:
        logger.warning("agent job %s: could not build the run close (non-fatal)", job.get("id"), exc_info=True)
        return None


def finalize_legacy(
    job: Mapping[str, Any],
    lease_token: str,
    status: str,
    *,
    result: Any = None,
    error: str | None = None,
    answer: Any = None,
    completion: str | None = None,
    retry_in_seconds: int | None = None,
) -> dict[str, Any]:
    from app.chat.agent_jobs import deliveries_for, without_run_report

    return _runs().finalize_legacy_agent_job(
        job["id"],
        lease_token,
        status,
        result=without_run_report(job, dict(result)) if isinstance(result, dict) else result,
        error=error,
        retry_in_seconds=retry_in_seconds,
        run_terms=_run_terms(job, status, result, error),
        completion_verified=completion_verified(completion),
        answer=answer,
        deliveries_for=deliveries_for,
    )


def _reaped_run_terms(row: dict[str, Any]) -> Any:
    return _run_terms(row, "failed", None, row.get("error"))


def close_reaped_runs_hook(conn: Any, rows: list[dict[str, Any]]) -> None:
    from app.chat.agent_jobs import deliveries_for
    from src.repositories.agent_runs_pg import close_reaped_runs

    close_reaped_runs(conn, rows, run_terms_for=_reaped_run_terms, deliveries_for=deliveries_for)


def _protocol() -> Any:
    from app.chat.agent_jobs import protocol

    return protocol()


def request_cancel(run_id: str, user_id: str) -> dict[str, Any]:
    from app.chat import agent_jobs

    run = _runs().get(run_id)
    if run is None:
        return {"state": CANCEL_MISSING, "run_id": run_id}
    if run.get("trigger_kind") == CHAT_TRIGGER_KIND:
        return {"state": CANCEL_CHAT_RUN, "run_id": run_id}
    job_id = run.get("job_id")
    binding = _protocol().get_binding(job_id) if job_id else None
    if binding is not None and job_id:
        from src.repositories import jobs_repo

        job = jobs_repo().get(job_id) or {"id": job_id}
        decision = _protocol().request_run_cancel(
            job_id, run_id, user_id, deliveries_for=lambda status: agent_jobs.deliveries_for(job, status)
        )
        if decision["state"] == CANCEL_STOPPED:
            agent_jobs.after_terminal(job_id)
    else:
        decision = _runs().request_cancel(run_id, user_id, deliveries_for=agent_jobs.deliveries_for)
    if decision["state"] == CANCEL_REQUESTED and decision.get("dispatched") and decision.get("session_id"):
        try:
            decision["signal"] = signal_run(decision["session_id"], decision.get("turn_id"), run_id)
        except Exception:
            logger.warning(
                "agent run %s: the cancel signal could not be sent; the sweep retries it", run_id, exc_info=True
            )
            decision["signal"] = SIGNAL_PENDING_RETRY
    return decision


def _manager_and_loop() -> tuple[Any, asyncio.AbstractEventLoop | None]:
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    return get_current_chat_manager(), get_current_chat_loop()


def _on_loop(loop: asyncio.AbstractEventLoop, coro: Coroutine[Any, Any, Any]) -> Any:
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=SIGNAL_TIMEOUT_S)
    except TimeoutError:
        future.cancel()
        raise


def _publish(session_id: str, command: str, extra: dict[str, Any]) -> None:
    from app.chat import inbound

    asyncio.run(inbound.publish_control(session_id, command, extra={k: v for k, v in extra.items() if v}))


def signal_run(session_id: str, turn_id: str | None, run_id: str, *, running_only: bool = False) -> str:
    only = {"running_only": True} if running_only else {}
    manager, loop = _manager_and_loop()
    if manager is not None and loop is not None:
        outcome = _on_loop(loop, manager.cancel(session_id, expected_turn_id=turn_id, run_id=run_id, **only))
        return SIGNAL_FORWARDED if outcome == "published" else str(outcome)
    from app.chat import routing

    if routing.owner_of(session_id) is None:
        return SIGNAL_NOT_RUNNING_HERE
    _publish(session_id, CONTROL_CANCEL, {"turn_id": turn_id, "run_id": run_id, **{k: "1" for k in only}})
    return SIGNAL_FORWARDED


def stop_chat_turn(chat_id: str, turn_id: str, actor_id: str) -> None:
    if _chat_stops_enabled():
        request_turn_cancel(chat_id, [turn_id], actor_id)
    else:
        signal_turn(chat_id, turn_id)


def stop_turns_of_paused_agents(limit: int = SWEEP_BATCH) -> int:
    from src.repositories import agent_pauses_repo
    from src.repositories.agent_pauses_pg import PAUSE_CANCELLER

    stopped = 0
    for row in agent_pauses_repo().active_chat_turns_of_paused_agents(limit):
        try:
            agent_id = str(row["agent_id"])
            with agent_pauses_repo().dispatch_guard(agent_id) as paused:
                if not paused:
                    continue
                agent_pauses_repo().flag_run(str(row["run_id"]))
            if not agent_pauses_repo().is_paused(agent_id):
                continue
            stop_chat_turn(str(row["session_id"]), str(row["turn_id"]), PAUSE_CANCELLER)
            stopped += 1
        except Exception:
            logger.warning(
                "paused agent: stopping the chat turn %s of %s failed",
                row.get("turn_id"),
                row.get("session_id"),
                exc_info=True,
            )
    return stopped


def request_turn_cancel(chat_id: str, turn_ids: list[str], user_id: str) -> list[dict[str, Any]]:
    from src.repositories import chat_turns_repo

    repo = chat_turns_repo()
    decisions: list[dict[str, Any]] = []
    for turn_id in dict.fromkeys(turn_ids):
        request = repo.request_stop(chat_id, turn_id, user_id)
        from app.chat.copilot_background_runs import cancel_children

        cancel_children(chat_id, turn_id, user_id)
        decision: dict[str, Any] = {"turn_id": turn_id, "state": request.state, "signal": None}
        if request.state == CHAT_STOP_REQUESTED:
            try:
                decision["signal"] = signal_turn(chat_id, turn_id)
            except Exception:
                logger.warning(
                    "chat turn %s of %s: the stop signal could not be sent; the sweep retries it",
                    turn_id,
                    chat_id,
                    exc_info=True,
                )
                decision["signal"] = SIGNAL_PENDING_RETRY
        decisions.append(decision)
    return decisions


def _retry_turn_stops(limit: int) -> dict[str, int]:
    from src.repositories import chat_turns_repo

    counts = {"signalled": 0, "escalated": 0, "skipped": 0, "errors": 0}
    repo = chat_turns_repo()
    for row in repo.claim_unconfirmed_stops(limit):
        try:
            outcome = _retry_one_turn_stop(row)
            counts[outcome] += 1
            if outcome in ("signalled", "escalated"):
                repo.record_stop_attempt(str(row["chat_id"]), str(row["turn_id"]))
        except Exception:
            logger.warning(
                "chat turn stop sweep: retrying %s of %s failed", row.get("turn_id"), row.get("chat_id"), exc_info=True
            )
            counts["errors"] += 1
            try:
                repo.record_stop_attempt(str(row["chat_id"]), str(row["turn_id"]))
            except Exception:
                logger.warning("chat turn stop sweep: counting the failed attempt failed", exc_info=True)
    return counts


def _retry_one_turn_stop(row: Mapping[str, Any]) -> str:
    from app.chat import routing

    chat_id = str(row["chat_id"])
    turn_id = str(row["turn_id"])
    owner = routing.owner_state(chat_id)
    if not owner.resolved:
        return "skipped"
    if int(row.get("attempts") or 0) < TARGETED_SIGNAL_ATTEMPTS:
        signal_turn(chat_id, turn_id)
        return "signalled"
    return _escalate_turn_stop(chat_id, turn_id, owner.owner)


def _escalate_turn_stop(chat_id: str, turn_id: str, owner: str | None) -> str:
    from app.chat import inbound, routing

    manager, loop = _manager_and_loop()
    op_id = inbound.new_kill_op_id()
    if owner is not None and not (manager is not None and loop is not None and owner == routing.this_gateway_id()):
        _publish(chat_id, CONTROL_CANCEL_TEARDOWN, {"op_id": op_id, "turn_id": turn_id, "chat_turn": "1"})
        return "escalated"
    if manager is None or loop is None:
        return "skipped"
    _on_loop(loop, manager.stop_turn_teardown(chat_id, op_id, turn_id=turn_id))
    return "escalated"


def signal_turn(chat_id: str, turn_id: str) -> str:
    manager, loop = _manager_and_loop()
    if manager is not None and loop is not None:
        outcome = _on_loop(loop, manager.signal_turn_cancel(chat_id, turn_id))
        return SIGNAL_FORWARDED if outcome == "published" else str(outcome)
    from app.chat import routing

    if routing.owner_of(chat_id) is None:
        return SIGNAL_NOT_RUNNING_HERE
    _publish(chat_id, CONTROL_CANCEL, {"turn_id": turn_id, "signal_only": "1"})
    return SIGNAL_FORWARDED


def retry_unconfirmed(limit: int = SWEEP_BATCH) -> dict[str, Any]:
    if not _use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    counts = {"signalled": 0, "escalated": 0, "skipped": 0, "errors": 0}
    for row in _runs().claim_unconfirmed_cancels(limit):
        try:
            counts[_retry_one(row)] += 1
        except Exception:
            logger.warning("agent run cancel sweep: retrying %s failed", row.get("run_id"), exc_info=True)
            counts["errors"] += 1
    if _chat_stops_enabled():
        for key, value in _retry_turn_stops(limit).items():
            counts[key] += value
    return {"status": "ok", **counts}


def _chat_stops_enabled() -> bool:
    from app.chat.durable_turns import enabled

    return enabled()


def _retry_one(row: Mapping[str, Any]) -> str:
    from app.chat import routing

    session_id = row.get("session_id")
    if not session_id:
        return "skipped"
    owner = routing.owner_state(session_id)
    if not owner.resolved:
        return "skipped"
    if int(row.get("attempts") or 0) < TARGETED_SIGNAL_ATTEMPTS:
        signal_run(session_id, row.get("turn_id"), row["run_id"])
        return "signalled"
    return _escalate(row, owner.owner)


def _escalate(row: Mapping[str, Any], owner: str | None) -> str:
    from app.chat import inbound, routing

    session_id = str(row["session_id"])
    manager, loop = _manager_and_loop()
    if owner is not None:
        op_id = inbound.new_kill_op_id()
        if manager is not None and loop is not None and owner == routing.this_gateway_id():
            _on_loop(
                loop, manager.cancel_teardown(session_id, op_id, turn_id=row.get("turn_id"), run_id=row.get("run_id"))
            )
        else:
            _publish(
                session_id,
                CONTROL_CANCEL_TEARDOWN,
                {"op_id": op_id, "turn_id": row.get("turn_id"), "run_id": row.get("run_id")},
            )
        return "escalated"
    if manager is None or loop is None:
        return "skipped"
    _on_loop(
        loop, manager.terminate_unowned_for_cancel(session_id, turn_id=row.get("turn_id"), run_id=row.get("run_id"))
    )
    return "escalated"


def confirm_cancel(run_id: str) -> bool:
    try:
        return bool(_runs().confirm_cancel(run_id))
    except Exception:
        logger.warning("agent run %s: recording the stop evidence failed", run_id, exc_info=True)
        return False


def confirm_session_cancels(session_id: str) -> int:
    if not session_id:
        return 0
    return int(_runs().confirm_cancels_for_session(session_id))


def confirm_cancels_for_session(session_id: str) -> int:
    try:
        return int(_runs().confirm_cancels_for_session(session_id))
    except Exception:
        logger.warning("session %s: recording the stop evidence failed", session_id, exc_info=True)
        return 0


def hold_unresolved_cancel(run_id: str, session_id: str, turn_id: str) -> Any:
    if not _use_pg():
        return None
    return _runs().hold_unresolved_cancel(run_id, session_id, turn_id)


def cancel_requested(run_id: str) -> bool:
    if not _use_pg():
        return False
    return bool(_runs().cancel_requested(run_id))


def cancelled_run_for_turn(session_id: str, turn_id: str) -> str | None:
    if not _use_pg():
        return None
    return _runs().cancelled_run_for_turn(session_id, turn_id)


def cancelled_run_for_session(session_id: str) -> str | None:
    if not _use_pg():
        return None
    return _runs().cancelled_run_for_session(session_id)
