from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from cli.lib.snapshot import snapshot_dir
from cli.snapshot_meta import SnapshotMeta, list_snapshots
from src.sql_length import DEFAULT_MAX_SQL_BYTES


def _fetched_at(meta: SnapshotMeta) -> datetime | None:
    try:
        fetched = datetime.fromisoformat(meta.fetched_at)
    except (TypeError, ValueError):
        return None
    return fetched if fetched.tzinfo else fetched.replace(tzinfo=UTC)


def _age_label(fetched: datetime, now: datetime) -> str:
    seconds = max(0, int((now - fetched).total_seconds()))
    if seconds >= 86400:
        return f"{seconds // 86400}d"
    if seconds >= 3600:
        return f"{seconds // 3600}h"
    return f"{seconds // 60}m"


def _snapshot_notice(meta: SnapshotMeta, now: datetime, surface: str) -> str:
    fetched = _fetched_at(meta)
    when = "at an unknown time" if fetched is None else f"{fetched.date().isoformat()} ({_age_label(fetched, now)} old)"
    table = "" if meta.table_id.lower() == meta.name.lower() else f" on '{meta.table_id}'"
    if surface == "mcp":
        server = f'the `query` tool with scope="server"{table} reads the server table'
    else:
        server = (
            f"agnes query --remote{table} reads the server table, "
            f"agnes snapshot refresh {meta.name} updates the snapshot"
        )
    return f"[snapshot] '{meta.name}' read from a local snapshot fetched {when}; {server}"


def _view_reads_snapshot(view_sql: str, name: str) -> bool:
    return re.search(rf"user[\\/]+snapshots[\\/]+{re.escape(name)}\.parquet", view_sql, re.IGNORECASE) is not None


def _snapshots_read(conn, sql: str, workspace: Path | None) -> list[SnapshotMeta]:
    if workspace is None:
        return []
    try:
        lowered = sql.lower()
        metas = {m.name.lower(): m for m in list_snapshots(snapshot_dir(workspace)) if m.name.lower() in lowered}
        if not metas:
            return []
        from src.sql_gate.parse import Refusal, parse_sql

        parsed = parse_sql(sql, max_bytes=DEFAULT_MAX_SQL_BYTES)
        if isinstance(parsed, Refusal):
            return []
        database = conn.execute("SELECT lower(current_database())").fetchone()[0]
        named = {
            r.name: metas[r.name]
            for r in parsed.relations
            if r.catalog in ("", database) and r.schema in ("", "main") and r.name in metas
        }
        if not named:
            return []
        views = dict(
            conn.execute(
                "SELECT lower(view_name), sql FROM duckdb_views() "
                "WHERE NOT internal AND schema_name = 'main' AND database_name = current_database()"
            ).fetchall()
        )
    except Exception:
        return []
    return [meta for name, meta in named.items() if _view_reads_snapshot(views.get(name) or "", meta.name)]


def snapshot_notices(conn, sql: str, workspace: Path | None, *, surface: str = "cli") -> list[str]:
    now = datetime.now(UTC)
    return [_snapshot_notice(meta, now, surface) for meta in _snapshots_read(conn, sql, workspace)]
