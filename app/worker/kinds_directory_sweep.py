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


def run_directory_source_event(payload: dict) -> dict:
    from src.people.switch import people_enabled
    from src.repositories import use_pg

    if not use_pg() or not people_enabled():
        return {"skipped": "people_disabled"}
    source = str(payload.get("source") or "")
    person = str(payload.get("person") or "")
    if not source or not person:
        return {"skipped": "bad_payload"}
    from app.auth.directory_sync import hr_sweep

    result = hr_sweep.refresh_person(source, person)
    logger.info("directory source event: %s", result)
    if result.get("failed"):
        raise RuntimeError(result.get("message") or "directory source event failed")
    return result
