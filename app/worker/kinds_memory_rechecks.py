from __future__ import annotations

import time

from app.instance_config import get_memory_config
from src.corporate_memory.autopilot import autopilot_on
from src.repository_errors import RequiresPostgresBackend

KIND = "corporate-memory-recheck"
RECHECK_TICK_BUDGET_SECONDS = 780


def _require_postgres() -> None:
    from src.repositories import memory_checks_repo

    memory_checks_repo()


def _chat_runtime():
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    return get_current_chat_manager(), get_current_chat_loop()


def run_corporate_memory_rechecks(payload: dict) -> dict:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    if autopilot_on():
        return {"status": "skipped", "reason": "brain_autopilot on"}
    try:
        _require_postgres()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    manager, loop = _chat_runtime()
    if manager is None or loop is None:
        return {"status": "skipped", "reason": "no chat runtime in this process"}
    from app.auth.system_users import ensure_memory_check_runner_user
    from app.chat.check_executor import ChatTurnExecutor
    from app.worker.kinds_corporate_memory import _build_extractor
    from app.worker.kinds_memory_checks import _catalog
    from src.corporate_memory.recheck_runner import backfill_on, run_rechecks

    runner = ensure_memory_check_runner_user()
    stats = run_rechecks(
        executor=ChatTurnExecutor(manager, loop),
        deadline=time.monotonic() + RECHECK_TICK_BUDGET_SECONDS,
        extractor=_build_extractor(),
        catalog=_catalog(runner) if backfill_on() else None,
    )
    if stats.get("checked") or stats.get("stale_retire_proposals"):
        from app.services.admin_queue_notify import refresh_waiting_counts

        refresh_waiting_counts()
    return {"status": "ok", **stats}
