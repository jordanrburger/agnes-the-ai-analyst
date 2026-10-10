from __future__ import annotations

from pathlib import Path
from typing import Literal

from cli.query_hints import missing_table, scope_line

Scope = Literal["local", "server"]


class LocalDbMissing(Exception):
    pass


class LocalTableMiss(Exception):
    def __init__(self, table: str, original: Exception):
        super().__init__(str(original))
        self.table = table
        self.original = original


def no_local_data_note() -> str:
    return scope_line("no local data yet — running server-side")


def table_miss_note(table: str) -> str:
    return scope_line(f"'{table}' not found locally — running server-side")


def local_db_path(workspace: Path | None) -> Path | None:
    if workspace is None:
        return None
    db_path = workspace / "user" / "duckdb" / "analytics.duckdb"
    return db_path if db_path.exists() else None


def decide_scope(sql: str, workspace: Path | None) -> tuple[Scope, str | None]:
    if local_db_path(workspace) is None:
        return "server", no_local_data_note()
    return "local", None


def classify_local_failure(exc: Exception) -> LocalTableMiss | None:
    table = missing_table(str(exc))
    return LocalTableMiss(table, exc) if table else None
