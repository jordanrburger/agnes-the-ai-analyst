from __future__ import annotations

import time
from collections.abc import Iterable, Mapping

from app.instance_config import get_memory_config, get_session_analysis_config
from src.repository_errors import RequiresPostgresBackend

CHECK_TICK_BUDGET_SECONDS = 780


def _require_postgres() -> None:
    from src.repositories import memory_checks_repo

    memory_checks_repo()


def _chat_runtime():
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    return get_current_chat_manager(), get_current_chat_loop()


def _ids(rows: Iterable) -> frozenset[str]:
    return frozenset(str(row["id"]) for row in rows if isinstance(row, Mapping) and row.get("id"))


def _catalog():
    from src.corporate_memory.check_runner import Catalog
    from src.repositories import metric_repo, table_registry_repo

    return Catalog(tables=_ids(table_registry_repo().list_all()), metrics=_ids(metric_repo().list()))


def run_corporate_memory_checks(payload: dict) -> dict:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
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
    from src.corporate_memory.check_runner import run_checks

    ensure_memory_check_runner_user()
    cfg = get_session_analysis_config() or {}
    stats = run_checks(
        executor=ChatTurnExecutor(manager, loop),
        extractor=_build_extractor(cfg.get("model")),
        deadline=time.monotonic() + CHECK_TICK_BUDGET_SECONDS,
        catalog=_catalog(),
    )
    return {"status": "ok", **stats}
