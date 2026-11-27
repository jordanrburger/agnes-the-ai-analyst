from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime, timedelta
from collections.abc import Iterable, Mapping, Sequence

from app.instance_config import get_memory_config
from src.corporate_memory.autopilot import autopilot_on
from src.session_analysis.skill_checks import checked_target_kinds
from app.worker.registry import Deferred, job_max_attempts
from src.repositories import jobs_repo
from src.repository_errors import RequiresPostgresBackend

KIND = "corporate-memory-check"
CHECK_TICK_BUDGET_SECONDS = 780
CHECK_REQUEST_PRIORITY = 10
BUSY_WAIT = timedelta(seconds=30)
BUSY_WAITS = 26


def _require_postgres() -> None:
    from src.repositories import memory_checks_repo

    memory_checks_repo()


def _chat_runtime():
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    return get_current_chat_manager(), get_current_chat_loop()


def _ids(rows: Iterable) -> frozenset[str]:
    return frozenset(str(row["id"]) for row in rows if isinstance(row, Mapping) and row.get("id"))


def _catalog(runner: Mapping):
    from src.corporate_memory.check_runner import Catalog
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo, table_registry_repo

    tables = _ids(table_registry_repo().list_all())
    readable = get_accessible_tables(dict(runner))
    if readable is not None:
        tables = tables & frozenset(readable)
    return Catalog(tables=tables, metrics=_ids(metric_repo().list()))


def request_key(proposals: Sequence[Mapping]) -> str:
    generation = sorted(f"{p['id']}@{p['updated_at'].isoformat()}" for p in proposals)
    return f"{KIND}:{hashlib.sha256(','.join(generation).encode()).hexdigest()[:16]}"


def enqueue_memory_checks(proposals: Sequence[Mapping]) -> dict | None:
    return jobs_repo().enqueue(
        KIND,
        {"proposal_ids": sorted({p["id"] for p in proposals})},
        priority=CHECK_REQUEST_PRIORITY,
        max_attempts=job_max_attempts(KIND),
        idempotency_key=request_key(proposals),
    )


def run_corporate_memory_checks(payload: dict) -> dict | Deferred:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    if autopilot_on() and not checked_target_kinds():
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
    from src.corporate_memory.check_runner import RUN_IN_PROGRESS, run_checks

    runner = ensure_memory_check_runner_user()
    stats = run_checks(
        executor=ChatTurnExecutor(manager, loop),
        extractor=_build_extractor(),
        deadline=time.monotonic() + CHECK_TICK_BUDGET_SECONDS,
        catalog=_catalog(runner),
        proposal_ids=payload.get("proposal_ids"),
    )
    waits = int(payload.get("busy_waits") or 0)
    if stats == RUN_IN_PROGRESS and payload.get("proposal_ids") and waits < BUSY_WAITS:
        return Deferred(datetime.now(UTC) + BUSY_WAIT, {**payload, "busy_waits": waits + 1})
    return {"status": "ok", **stats}
