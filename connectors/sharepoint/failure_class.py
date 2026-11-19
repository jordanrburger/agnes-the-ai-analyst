from __future__ import annotations

from typing import Any

DATABASE_BOUND_MARKERS = (
    "canceling statement due to statement timeout",
    "canceling statement due to lock timeout",
    "psycopg.errors.QueryCanceled",
    "psycopg.errors.LockNotAvailable",
)


def _names_a_database_bound(text: str) -> bool:
    return any(marker in text for marker in DATABASE_BOUND_MARKERS)


def ingest_error_class(exc: BaseException) -> str:
    from src.db_pg import exceeded_statement_bound
    from src.ingest.convert import ERROR_CLASS_INGEST_ERROR, ERROR_CLASS_OTHER

    if exceeded_statement_bound(exc) or _names_a_database_bound(str(exc)):
        return ERROR_CLASS_OTHER
    return ERROR_CLASS_INGEST_ERROR


def effective_error_class(entry: dict[str, Any]) -> str | None:
    from src.ingest.convert import ERROR_CLASS_INGEST_ERROR, ERROR_CLASS_OTHER

    stored = entry.get("error_class")
    if stored == ERROR_CLASS_INGEST_ERROR and _names_a_database_bound(str(entry.get("last_error") or "")):
        return ERROR_CLASS_OTHER
    return stored
