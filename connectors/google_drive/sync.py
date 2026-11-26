from __future__ import annotations

import logging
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
from src.ingest.scheduled_document_sync import DELETION_REFUSED, record_run, sync_settings
from src.ingest.scheduled_document_sync import run_due as run_due
from src.ingest.langchain_source import Loader, UnsafeDeletion

logger = logging.getLogger(__name__)

SOURCE_TYPE = "google_drive"
EMPTY_DOCUMENT = "EmptyDocument"
FAILURE_SAMPLE_CHARS = 200


class SyncUnavailable(RuntimeError):
    pass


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


def sync_connection(row: dict[str, Any], *, force: bool, job_id: Any) -> tuple[dict[str, int] | None, str | None]:
    from src.ingest.langchain_source import LangChainSource
    from src.ingest.source_sync import sync_documents

    connection_id = str(row["id"])
    config = sync_settings(row)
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
    record_run(connection_id, config, started=started, job_id=job_id, counts=counts, error=error)
    return counts, error
