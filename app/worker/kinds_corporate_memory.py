from __future__ import annotations

import logging

from app.instance_config import get_memory_config
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)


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
