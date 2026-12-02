from __future__ import annotations

import json
import logging
import time

from app.instance_config import get_memory_config, get_session_analysis_config
from app.services.admin_queue_notify import refresh_waiting_counts
from app.services.memory_improvement_profile import get_memory_improvement_policy_text
from app.switches import switch_value
from app.worker.registry import Deferred, job_max_attempts
from src.corporate_memory.autopilot import autopilot_on
from src.corporate_memory.autopilot import sweep as autopilot_sweep
from src.corporate_memory.backlog_regroup import COUNTS, UNFINISHED
from src.corporate_memory.checks import request_memory_checks
from src.corporate_memory.improvement_agent import improve_conversation, run_improvement
from src.corporate_memory.retrieval import default_embedder
from src.repositories import jobs_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

KIND = "corporate-memory-improve"
IMPROVE_TICK_BUDGET_SECONDS = 240
DIRECT_TICK_BUDGET_SECONDS = 120
AUTOPILOT_SWEEP_BUDGET_SECONDS = 240
DIRECT_PAYLOAD = {"only": "direct"}
BACKLOG_PAYLOAD = {"only": "backlog"}
CONVERSATION = "conversation"
CAPTURE_WAITS = 10
CAPTURE_WAIT_SECONDS = 30
_DIRECT_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :improve_kind AND status = 'queued' "
    "AND payload_json = :improve_payload)"
)


def enqueue_conversation_improvement(source: str, thread_id: str, *, fast_path_turn: int | None = None) -> bool:
    from src.job_priority import PERSON_STARTED

    payload = {"only": CONVERSATION, "source": source, "thread_id": thread_id, "fast_path_turn": fast_path_turn}
    try:
        row = jobs_repo().enqueue(
            KIND,
            payload,
            priority=PERSON_STARTED,
            max_attempts=job_max_attempts(KIND),
            require_sql=_DIRECT_NOT_QUEUED,
            require_params={"improve_kind": KIND, "improve_payload": json.dumps(payload)},
            lock_key=f"{KIND}:{source}:{thread_id}",
        )
    except Exception:
        logger.warning(
            "memory-improvement: could not queue %s/%s; the hourly run picks it up", source, thread_id, exc_info=True
        )
        return False
    return row is not None


def _improve_conversation(payload: dict) -> dict | Deferred:
    from datetime import UTC, datetime, timedelta

    from src.repositories import fast_path_decisions_repo

    source, thread_id = str(payload.get("source") or ""), str(payload.get("thread_id") or "")
    stats = improve_conversation(
        _build_extractor(),
        source=source,
        thread_id=thread_id,
        deadline=time.monotonic() + IMPROVE_TICK_BUDGET_SECONDS,
        policy=get_memory_improvement_policy_text(),
        embed=default_embedder(),
    )
    waits = int(payload.get("waits") or 0)
    if not stats.get("conversations") and waits < CAPTURE_WAITS:
        return Deferred(datetime.now(UTC) + timedelta(seconds=CAPTURE_WAIT_SECONDS), {**payload, "waits": waits + 1})
    proposal_ids = list(stats.get("proposal_ids") or [])
    checks = request_memory_checks(proposal_ids) if proposal_ids and not autopilot_on() else {"status": "none"}
    if proposal_ids:
        refresh_waiting_counts()
    if payload.get("fast_path_turn") is not None:
        fast_path_decisions_repo().mark_improved(
            source=source,
            thread_id=thread_id,
            turn_index=int(payload["fast_path_turn"]),
            at=datetime.now(UTC),
            proposal_ids=proposal_ids,
        )
    return {"status": "ok", **stats, "checks": checks}


def _continue_backlog(backlog: dict | None, *, backlog_only: bool) -> bool:
    if not backlog or not backlog.get(UNFINISHED):
        return False
    if backlog_only and not any(backlog.get(key) for key in COUNTS):
        return False
    try:
        row = jobs_repo().enqueue(
            KIND,
            BACKLOG_PAYLOAD,
            max_attempts=job_max_attempts(KIND),
            require_sql=_DIRECT_NOT_QUEUED,
            require_params={"improve_kind": KIND, "improve_payload": json.dumps(BACKLOG_PAYLOAD)},
            lock_key=f"{KIND}:backlog",
        )
    except Exception:
        logger.warning("memory-improvement: could not queue the next backlog run; the hourly run goes on", exc_info=True)
        return False
    return row is not None


def enqueue_direct_improvement() -> bool:
    try:
        row = jobs_repo().enqueue(
            KIND,
            DIRECT_PAYLOAD,
            max_attempts=job_max_attempts(KIND),
            require_sql=_DIRECT_NOT_QUEUED,
            require_params={"improve_kind": KIND, "improve_payload": json.dumps(DIRECT_PAYLOAD)},
            lock_key=f"{KIND}:direct",
        )
    except Exception:
        logger.warning("memory-improvement: could not queue a direct run; the hourly run picks it up", exc_info=True)
        return False
    return row is not None


def _require_postgres() -> None:
    from src.repositories import memory_signals_repo

    memory_signals_repo()


def _build_extractor():
    from src.corporate_memory.llm_client import build_memory_extractor

    return build_memory_extractor()


def run_corporate_memory_improve(payload: dict) -> dict | Deferred:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    if get_session_analysis_config() is None:
        return {"status": "skipped", "reason": "session_analysis disabled"}
    try:
        _require_postgres()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    if payload.get("only") == CONVERSATION:
        if payload.get("fast_path_turn") is not None and not switch_value("brain_fast_path"):
            return {"status": "skipped", "reason": "brain_fast_path off"}
        return _improve_conversation(payload)
    extractor = _build_extractor()
    direct_only = payload.get("only") == "direct"
    backlog_only = payload.get("only") == BACKLOG_PAYLOAD["only"]
    budget = DIRECT_TICK_BUDGET_SECONDS if direct_only else IMPROVE_TICK_BUDGET_SECONDS
    stats = run_improvement(
        extractor,
        deadline=time.monotonic() + budget,
        policy=get_memory_improvement_policy_text(),
        embed=default_embedder(),
        direct_only=direct_only,
        backlog_only=backlog_only,
    )
    if not direct_only and not backlog_only:
        stats["vectors"] = _refresh_vectors()
    if stats.get("backlog") is not None:
        stats["backlog_continued"] = _continue_backlog(stats["backlog"], backlog_only=backlog_only)
    if autopilot_on():
        return {"status": "ok", **stats, "autopilot": _autopilot_sweep(direct_only or backlog_only)}
    try:
        checks = request_memory_checks(stats.get("proposal_ids") or [])
    except Exception:
        logger.exception("memory-improvement: requesting checks for the new proposals failed")
        checks = {"status": "error", "reason": "internal_error"}
    if stats.get("proposal_ids"):
        refresh_waiting_counts()
    return {"status": "ok", **stats, "checks": checks}


def _refresh_vectors() -> dict:
    from src.corporate_memory.item_vectors import refresh_all

    try:
        return refresh_all()
    except Exception:
        logger.exception("memory-improvement: refreshing the stored vectors of open questions and gaps failed")
        return {"status": "error", "reason": "internal_error"}


def _autopilot_sweep(direct_only: bool) -> dict:
    if direct_only:
        refresh_waiting_counts()
        return {"status": "skipped", "reason": "direct run"}
    try:
        swept = autopilot_sweep(deadline=time.monotonic() + AUTOPILOT_SWEEP_BUDGET_SECONDS)
    except Exception:
        logger.exception("brain autopilot: the sweep failed; the next hourly run retries")
        swept = {"status": "error", "reason": "internal_error"}
    refresh_waiting_counts()
    return {key: value for key, value in swept.items() if key != "results"}
