from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

from connectors.google_drive.loader import (
    DriveFolderInvalid,
    DriveFolderLoader,
    DriveListingIncomplete,
    ServiceAccountInvalid,
    ServiceAccountMissing,
    drive_error_reason,
    google_drive_dependencies,
    load_service_account,
)
from src.connection_specs import GOOGLE_DRIVE_DEFAULT_SCHEDULE
from src.ingest.langchain_source import Loader, UnsafeDeletion

logger = logging.getLogger(__name__)

SOURCE_TYPE = "google_drive"
MAX_CONNECTIONS_PER_SWEEP = 10
SWEEP_BUDGET_SECONDS = 1200
EMPTY_DOCUMENT = "EmptyDocument"
FAILURE_SAMPLE_CHARS = 200
DELETION_REFUSED = "Nothing was deleted"


class SyncUnavailable(RuntimeError):
    pass


def run_due(payload: dict[str, Any] | None) -> dict[str, Any]:
    from src.repositories import source_connections_repo, use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres"}
    payload = payload or {}
    only = str(payload.get("connection_id") or "").strip()
    force = payload.get("force") is True
    rows = source_connections_repo().list(source_type=SOURCE_TYPE)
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
        counts, error = _sync_connection(row, force=force, job_id=payload.get("job_id"))
        synced += 1
        for key, value in (counts or {}).items():
            totals[key if key != "failed_count" else "failed"] += value
        if error:
            errors.append({"slug": str(row.get("name") or row.get("id")), "error": error})
    if not only:
        taken = {str(row.get("id")) for row in selected}
        for row in rows:
            failure = _sync_state(_settings(row)).get("last_error")
            if failure and str(row.get("id")) not in taken:
                errors.append({"slug": str(row.get("name") or row.get("id")), "error": str(failure)})
    return {**totals, "connections": synced, "errors": errors}


def _totals() -> dict[str, int]:
    return {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0, "failed": 0, "deferred": 0}


def _settings(row: dict[str, Any]) -> dict[str, Any]:
    config = row.get("config")
    return config if isinstance(config, dict) else {}


def _sync_state(config: dict[str, Any]) -> dict[str, Any]:
    state = config.get("sync")
    return state if isinstance(state, dict) else {}


def _last_run_at(row: dict[str, Any]) -> str:
    return str(_sync_state(_settings(row)).get("last_run_at") or "")


def _is_due(row: dict[str, Any], now: datetime) -> bool:
    from src.scheduler import is_table_due

    schedule = str(_settings(row).get("schedule") or GOOGLE_DRIVE_DEFAULT_SCHEDULE)
    return is_table_due(schedule, _last_run_at(row) or None, now)


def _open_loader(connection_id: str, config: dict[str, Any]) -> Loader:
    available, message = google_drive_dependencies()
    if not available:
        raise SyncUnavailable(message)
    info = load_service_account(connection_id)
    return DriveFolderLoader(info, str(config["folder_id"]), recursive=config.get("recursive") is True)


def _require_collection(collection_id: str) -> None:
    from src.ingest.document_source_access import reserved_connection_id
    from src.repositories import file_corpora_repo

    collection = file_corpora_repo().get(collection_id)
    if collection is None or collection.get("deleted_at") is not None:
        raise SyncUnavailable("the Collection of this connection does not exist any more")
    if reserved_connection_id(collection_id) is not None:
        raise SyncUnavailable("the Collection is reserved by a document source with per-reader access")


def _failure_text(failed: dict[str, str]) -> str | None:
    real = [text for text in failed.values() if not text.startswith(f"{EMPTY_DOCUMENT}:")]
    if not real:
        return None
    return f"{len(real)} documents could not be stored, first: {real[0][:FAILURE_SAMPLE_CHARS]}"


def _unreadable_text(loader: Loader | None) -> str | None:
    unreadable = getattr(loader, "unreadable", None)
    if not unreadable:
        return None
    return f"{len(unreadable)} documents could not be read from Google Drive, first: {unreadable[0][:FAILURE_SAMPLE_CHARS]}"


def _sync_connection(row: dict[str, Any], *, force: bool, job_id: Any) -> tuple[dict[str, int] | None, str | None]:
    from src.ingest.langchain_source import LangChainSource
    from src.ingest.source_sync import sync_documents

    connection_id = str(row["id"])
    config = _settings(row)
    started = datetime.now(UTC).isoformat()
    counts: dict[str, int] | None = None
    error: str | None = None
    loader: Loader | None = None
    try:
        collection_id = str(config.get("collection_id") or "")
        if not collection_id or not config.get("folder_id"):
            raise SyncUnavailable("the connection has no folder or Collection yet")
        _require_collection(collection_id)
        loader = _open_loader(connection_id, config)
        source = LangChainSource(
            loader,
            collection_id,
            f"gdrive-{connection_id}",
            id_key="source",
            title_key="title",
            modified_key="when",
            allow_mass_delete=force,
            trust_empty_listing=True,
        )
        result = sync_documents(source, collection_id)
        counts = {
            "added": result.added,
            "updated": result.updated,
            "unchanged": result.unchanged,
            "deleted": result.deleted,
            "failed_count": len(result.failed),
        }
        error = _failure_text(result.failed) or _unreadable_text(loader)
    except UnsafeDeletion as exc:
        error = f"{exc}. {DELETION_REFUSED}. Check that the folder is still shared, then confirm the removal."
    except (
        SyncUnavailable,
        ServiceAccountMissing,
        ServiceAccountInvalid,
        DriveListingIncomplete,
        DriveFolderInvalid,
    ) as exc:
        error = str(exc)
    except Exception as exc:
        logger.warning("document source sync: connection %s failed", connection_id, exc_info=True)
        error = drive_error_reason(exc)
    _record(connection_id, config, started=started, job_id=job_id, counts=counts, error=error)
    return counts, error


def _record(
    connection_id: str,
    config: dict[str, Any],
    *,
    started: str,
    job_id: Any,
    counts: dict[str, int] | None,
    error: str | None,
) -> None:
    from src.repositories import source_connections_repo

    bookkeeping = dict(_sync_state(config))
    bookkeeping.update({"last_run_at": started, "last_job_id": job_id, "last_error": error})
    if counts is not None:
        bookkeeping["last_result"] = counts
    try:
        source_connections_repo().config_patch(connection_id, {"sync": bookkeeping})
    except Exception:
        logger.warning("document source sync: could not record the run of connection %s", connection_id, exc_info=True)
