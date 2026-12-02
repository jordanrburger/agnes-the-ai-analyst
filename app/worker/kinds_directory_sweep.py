from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def run_directory_sweep(payload: dict) -> dict:
    from src.people.switch import people_enabled
    from src.repositories import use_pg

    if not use_pg() or not people_enabled():
        return {"skipped": "people_disabled"}
    from app.auth.directory_sync import sweep

    result = sweep.run_due()
    logger.info("directory sweep: %s", result)
    return result
