"""Tell a local query's caller which local snapshots it read, and how old they are."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from cli.lib.snapshot import snapshot_dir
from cli.snapshot_meta import SnapshotMeta, list_snapshots

_INSPECT_LIMIT_BYTES = 1 << 20


def _fetched_at(meta: SnapshotMeta) -> datetime | None:
    try:
        fetched = datetime.fromisoformat(meta.fetched_at.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return fetched if fetched.tzinfo else fetched.replace(tzinfo=UTC)


def age_label(fetched: datetime, now: datetime) -> str:
    seconds = max(0, int((now - fetched).total_seconds()))
    if seconds >= 86400:
        return f"{seconds // 86400}d"
    if seconds >= 3600:
        return f"{seconds // 3600}h"
    return f"{seconds // 60}m"


def snapshot_notice(meta: SnapshotMeta, now: datetime, *, surface: str = "cli") -> str:
    fetched = _fetched_at(meta)
    when = "at an unknown time" if fetched is None else f"{fetched.date().isoformat()} ({age_label(fetched, now)} old)"
    if surface == "mcp":
        server = 'the `query` tool with scope="server" reads the server table'
    else:
        server = f"agnes query --remote reads the server table, agnes snapshot refresh {meta.name} updates the snapshot"
    return f"[snapshot] '{meta.name}' read from a local snapshot fetched {when}; {server}"


def _view_reads_snapshot(view_sql: str, name: str) -> bool:
    return re.search(rf"snapshots[\\/]+{re.escape(name)}\.parquet", view_sql, re.IGNORECASE) is not None


def snapshots_read(conn, sql: str, workspace: Path | None) -> list[SnapshotMeta]:
    if workspace is None:
        return []
    try:
        metas = {m.name.lower(): m for m in list_snapshots(snapshot_dir(workspace))}
        if not metas:
            return []
        from src.sql_gate.parse import Refusal, parse_sql

        parsed = parse_sql(sql, max_bytes=_INSPECT_LIMIT_BYTES)
        if isinstance(parsed, Refusal):
            return []
        named = [r.name for r in parsed.relations if r.schema in ("", "main") and r.name in metas]
        if not named:
            return []
        views = dict(
            conn.execute(
                "SELECT lower(view_name), sql FROM duckdb_views() WHERE NOT internal AND schema_name = 'main'"
            ).fetchall()
        )
    except Exception:
        return []
    found: list[SnapshotMeta] = []
    for name in dict.fromkeys(named):
        meta = metas[name]
        if _view_reads_snapshot(views.get(name) or "", meta.name):
            found.append(meta)
    return found


def snapshot_notices(conn, sql: str, workspace: Path | None, *, surface: str = "cli") -> list[str]:
    now = datetime.now(UTC)
    return [snapshot_notice(meta, now, surface=surface) for meta in snapshots_read(conn, sql, workspace)]
