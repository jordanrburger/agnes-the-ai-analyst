from __future__ import annotations

from typing import Any

LEGACY_DATABASE_BOUND_PREFIXES = (
    "ingest_error: (psycopg.errors.QueryCanceled)",
    "ingest_error: (psycopg.errors.LockNotAvailable)",
)


class IngestRejected(RuntimeError):
    def __init__(self, message: str, *, database_bound: bool) -> None:
        super().__init__(message)
        self.database_bound = database_bound


def ingest_rejected(filename: str, detail: dict[str, Any] | None) -> IngestRejected:
    detail = detail or {}
    return IngestRejected(
        f"ingest_file rejected {filename}: {detail.get('reason', 'unknown reason')}",
        database_bound=bool(detail.get("database_bound")),
    )


def ingest_error_class(exc: BaseException) -> str:
    from src.db_pg import exceeded_statement_bound
    from src.ingest.convert import ERROR_CLASS_INGEST_ERROR, ERROR_CLASS_OTHER

    if exceeded_statement_bound(exc) or getattr(exc, "database_bound", False):
        return ERROR_CLASS_OTHER
    return ERROR_CLASS_INGEST_ERROR


def effective_error_class(entry: dict[str, Any]) -> str | None:
    from src.ingest.convert import ERROR_CLASS_INGEST_ERROR, ERROR_CLASS_OTHER

    stored = entry.get("error_class")
    last_error = str(entry.get("last_error") or "")
    if stored == ERROR_CLASS_INGEST_ERROR and any(prefix in last_error for prefix in LEGACY_DATABASE_BOUND_PREFIXES):
        return ERROR_CLASS_OTHER
    return stored
