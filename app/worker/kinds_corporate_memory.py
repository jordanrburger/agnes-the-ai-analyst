from __future__ import annotations

import json
import logging
import time

from app.instance_config import get_memory_config, get_session_analysis_config
from app.services.memory_improvement_profile import get_memory_improvement_policy_text
from app.worker.registry import job_max_attempts
from src.corporate_memory.checks import request_memory_checks
from src.corporate_memory.improvement_agent import run_improvement
from src.corporate_memory.retrieval import default_embedder
from src.repositories import jobs_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

KIND = "corporate-memory-improve"
IMPROVE_TICK_BUDGET_SECONDS = 240
DIRECT_TICK_BUDGET_SECONDS = 120
DIRECT_PAYLOAD = {"only": "direct"}
_DIRECT_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :improve_kind AND status = 'queued' "
    "AND payload_json = :improve_payload)"
)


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
    direct_only = payload.get("only") == "direct"
    budget = DIRECT_TICK_BUDGET_SECONDS if direct_only else IMPROVE_TICK_BUDGET_SECONDS
    stats = run_improvement(
        extractor,
        deadline=time.monotonic() + budget,
        policy=get_memory_improvement_policy_text(),
        embed=default_embedder(),
        direct_only=direct_only,
    )
    try:
        checks = request_memory_checks(stats.get("proposal_ids") or [])
    except Exception:
        logger.exception("memory-improvement: requesting checks for the new proposals failed")
        checks = {"status": "error", "reason": "internal_error"}
    return {"status": "ok", **stats, "checks": checks}
