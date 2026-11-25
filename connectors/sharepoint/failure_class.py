from __future__ import annotations

from typing import Any

from src.db_pg import exceeded_statement_bound
from src.ingest.convert import ERROR_CLASS_INGEST_ERROR, ERROR_CLASS_OTHER

LEGACY_DATABASE_BOUND_MARKERS = (
    "ingest_error: (psycopg.errors.QueryCanceled)",
    "ingest_error: (psycopg.errors.LockNotAvailable)",
)


class IngestRejected(RuntimeError):
    def __init__(self, filename: str, detail: dict[str, Any] | None) -> None:
        detail = detail or {}
        super().__init__(f"ingest_file rejected {filename}: {detail.get('reason', 'unknown reason')}")
        self.database_bound = bool(detail.get("database_bound"))


def ingest_error_class(exc: BaseException) -> str:
    if exceeded_statement_bound(exc) or (isinstance(exc, IngestRejected) and exc.database_bound):
        return ERROR_CLASS_OTHER
    return ERROR_CLASS_INGEST_ERROR


def effective_error_class(entry: dict[str, Any]) -> str | None:
    stored = entry.get("error_class")
    if stored != ERROR_CLASS_INGEST_ERROR:
        return stored
    last_error = str(entry.get("last_error") or "")
    return ERROR_CLASS_OTHER if any(marker in last_error for marker in LEGACY_DATABASE_BOUND_MARKERS) else stored
