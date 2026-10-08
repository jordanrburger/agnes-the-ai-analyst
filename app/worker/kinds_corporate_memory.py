from __future__ import annotations

import logging
import time

from app.instance_config import get_memory_config, get_session_analysis_config
from app.services.memory_improvement_profile import get_memory_improvement_policy_text
from src.corporate_memory.improvement_agent import run_improvement
from src.corporate_memory.retrieval import default_embedder
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

IMPROVE_TICK_BUDGET_SECONDS = 240


def run_corporate_memory_import(payload: dict) -> dict:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    from src.corporate_memory.legacy_import import import_legacy_items

    try:
        result = import_legacy_items()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    logger.info("corporate-memory-import: %s", result)
    return {"status": "ok", **result}


def _require_postgres() -> None:
    from src.repositories import memory_signals_repo

    memory_signals_repo()


def _build_extractor(model: str | None):
    from app.worker.kinds_session_facets import resolve_ai_config
    from connectors.llm import create_extractor_from_env_or_config

    return create_extractor_from_env_or_config(resolve_ai_config(model))


def run_corporate_memory_improve(payload: dict) -> dict:
    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    cfg = get_session_analysis_config()
    if cfg is None:
        return {"status": "skipped", "reason": "session_analysis disabled"}
    try:
        _require_postgres()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    extractor = _build_extractor(cfg.get("model"))
    stats = run_improvement(
        extractor,
        deadline=time.monotonic() + IMPROVE_TICK_BUDGET_SECONDS,
        policy=get_memory_improvement_policy_text(),
        embed=default_embedder(),
    )
    return {"status": "ok", **stats}
