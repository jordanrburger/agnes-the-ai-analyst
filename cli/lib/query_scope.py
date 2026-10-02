"""The local-vs-server decision behind ``--scope auto``, shared by ``agnes query``
and the stdio MCP ``query`` tool so the two cannot drift.

Auto scope tries the local DuckDB first and falls back to server-side
execution in exactly two cases: there is no local database yet, or the
statement failed on a table name that does not resolve locally (it may be a
``query_mode='remote'`` or ``server_only`` table). Every other local failure
is a real error and is never retried on the server.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from cli.query_hints import missing_table

Scope = Literal["local", "server"]


class LocalDbMissing(Exception):
    """There is no local DuckDB file yet."""


class LocalTableMiss(Exception):
    """The query failed on an unresolvable table name that might be a
    `query_mode='remote'` or `server_only` table (DuckDB's "Table with name X
    does not exist")."""

    def __init__(self, table: str, original: Exception):
        super().__init__(str(original))
        self.table = table
        self.original = original


NO_LOCAL_DATA_NOTE = "[scope] no local data yet — running server-side"


def table_miss_note(table: str) -> str:
    return f"[scope] '{table}' not found locally — running server-side"


def local_db_path(workspace: Path | None) -> Path | None:
    """Path of the local analytics DB when it exists, else None."""
    if workspace is None:
        return None
    db_path = workspace / "user" / "duckdb" / "analytics.duckdb"
    return db_path if db_path.exists() else None


def decide_scope(sql: str, workspace: Path | None) -> tuple[Scope, str | None]:
    """Where ``--scope auto`` starts: ``("local", None)`` when a local DB
    exists, else ``("server", <[scope] note>)``.

    A statement that then fails on an unresolvable table is reclassified by
    :func:`classify_local_failure` — that part cannot be known without
    running it. ``sql`` is accepted so the decision can grow statement-aware
    rules without changing either caller.
    """
    if local_db_path(workspace) is None:
        return "server", NO_LOCAL_DATA_NOTE
    return "local", None


def classify_local_failure(exc: Exception) -> LocalTableMiss | None:
    """``LocalTableMiss`` when ``exc`` is the unresolvable-table shape that
    triggers the server fallback, else None (a real error)."""
    table = missing_table(str(exc))
    return LocalTableMiss(table, exc) if table else None
