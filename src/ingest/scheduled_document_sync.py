from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

from src.connection_specs import DOCUMENT_SYNC_DEFAULT_SCHEDULE

logger = logging.getLogger(__name__)

MAX_CONNECTIONS_PER_SWEEP = 10
SWEEP_BUDGET_SECONDS = 1200
DELETION_REFUSED = "Nothing was deleted"


def run_due(payload: dict[str, Any] | None) -> dict[str, Any]:
    from connectors.confluence import sync as confluence
    from connectors.google_drive import sync as drive
    from src.repositories import source_connections_repo, use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres"}
    payload = payload or {}
    only = str(payload.get("connection_id") or "").strip()
    force = payload.get("force") is True

    handlers = {drive.SOURCE_TYPE: drive.sync_connection, confluence.SOURCE_TYPE: confluence.sync_connection}
    repo = source_connections_repo()
    rows = [row for source_type in handlers for row in repo.list(source_type=source_type)]
    if only:
        chosen = [row for row in rows if row.get("id") == only]
        if not chosen:
            return {**_totals(), "connections": 0, "errors": [{"slug": only, "error": "connection not found"}]}
    else:
        now = datetime.now(UTC)
        chosen = sorted((row for row in rows if _is_due(row, now)), key=_last_run_at)
    selected = chosen[:MAX_CONNECTIONS_PER_SWEEP]
    totals = _totals()
    totals["deferred"] = len(chosen) - len(selected)
    errors: list[dict[str, str]] = []
    synced = 0
    deadline = time.monotonic() + SWEEP_BUDGET_SECONDS
    for row in selected:
        if time.monotonic() >= deadline:
            totals["deferred"] += 1
            continue
        counts, error = handlers[row["source_type"]](row, force=force, job_id=payload.get("job_id"))
        synced += 1
        for key, value in (counts or {}).items():
            totals[key if key != "failed_count" else "failed"] += value
        if error:
            errors.append({"slug": str(row.get("name") or row.get("id")), "error": error})
    if not only:
        taken = {str(row.get("id")) for row in selected}
        for row in rows:
            failure = sync_state(sync_settings(row)).get("last_error")
            if failure and str(row.get("id")) not in taken:
                errors.append({"slug": str(row.get("name") or row.get("id")), "error": str(failure)})
    return {**totals, "connections": synced, "errors": errors}


def _totals() -> dict[str, int]:
    return {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0, "failed": 0, "deferred": 0}


def sync_settings(row: dict[str, Any]) -> dict[str, Any]:
    config = row.get("config")
    return config if isinstance(config, dict) else {}


def sync_state(config: dict[str, Any]) -> dict[str, Any]:
    state = config.get("sync")
    return state if isinstance(state, dict) else {}


def _last_run_at(row: dict[str, Any]) -> str:
    return str(sync_state(sync_settings(row)).get("last_run_at") or "")


def _is_due(row: dict[str, Any], now: datetime) -> bool:
    from src.scheduler import is_table_due

    schedule = str(sync_settings(row).get("schedule") or DOCUMENT_SYNC_DEFAULT_SCHEDULE)
    return is_table_due(schedule, _last_run_at(row) or None, now)


def record_run(
    connection_id: str,
    config: dict[str, Any],
    *,
    started: str,
    job_id: Any,
    counts: dict[str, int] | None,
    error: str | None,
    inventory: dict[str, str] | None = None,
) -> None:
    from src.repositories import source_connections_repo

    bookkeeping = dict(sync_state(config))
    bookkeeping.update({"last_run_at": started, "last_job_id": job_id, "last_error": error})
    if counts is not None:
        bookkeeping["last_result"] = counts
    if inventory is not None:
        bookkeeping["inventory"] = inventory
    try:
        source_connections_repo().config_patch(connection_id, {"sync": bookkeeping})
    except Exception:
        logger.warning("document source sync: could not record the run of connection %s", connection_id, exc_info=True)
