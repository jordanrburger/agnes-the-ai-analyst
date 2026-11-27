from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
from sqlglot import exp

from src.duckdb_conn import _open_duckdb
from src.data_apps.views import HARD_MAX_ROW_LIMIT, ViewsError, parse_view_sql
from src.sql_ident import quote_ident

RETENTION_S = 3600
SNAPSHOT_TABLE = "snapshot"
QUERY_TIMEOUT_S = 15
MAX_SQL_CHARS = 20000
_ID_CHARS = frozenset("0123456789abcdef")


class SnapshotError(Exception):
    def __init__(self, code: str, status: int, detail: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class SnapshotMeta:
    id: str
    app_id: str
    caller_id: str
    action: str
    columns: tuple[str, ...]
    row_count: int
    created_at: float

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "table": SNAPSHOT_TABLE,
            "columns": list(self.columns),
            "row_count": self.row_count,
            "created_at": _iso(self.created_at),
            "expires_at": _iso(self.created_at + RETENTION_S),
        }


def _iso(ts: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC).isoformat()


def _root() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")) / "app_snapshots"


def _dir(app_id: str) -> Path:
    if not app_id or not set(app_id) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"):
        raise SnapshotError("snapshot_not_found", 404)
    return _root() / app_id


def _meta_path(app_id: str, snapshot_id: str) -> Path:
    if not snapshot_id or not set(snapshot_id) <= _ID_CHARS or len(snapshot_id) != 32:
        raise SnapshotError("snapshot_not_found", 404)
    return _dir(app_id) / f"{snapshot_id}.json"


def _read_meta(path: Path) -> SnapshotMeta | None:
    try:
        data = json.loads(path.read_text())
        return SnapshotMeta(
            id=data["id"],
            app_id=data["app_id"],
            caller_id=data["caller_id"],
            action=data["action"],
            columns=tuple(data["columns"]),
            row_count=int(data["row_count"]),
            created_at=float(data["created_at"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _remove(app_id: str, snapshot_id: str) -> None:
    base = _dir(app_id)
    for suffix in (".json", ".parquet"):
        try:
            (base / f"{snapshot_id}{suffix}").unlink()
        except OSError:
            pass


def purge_expired(app_id: str | None = None, *, now: float | None = None) -> int:
    now = time.time() if now is None else now
    removed = 0
    roots = [_dir(app_id)] if app_id else (list(_root().iterdir()) if _root().is_dir() else [])
    for root in roots:
        if not root.is_dir():
            continue
        for meta_file in root.glob("*.json"):
            meta = _read_meta(meta_file)
            if meta is None or meta.created_at + RETENTION_S <= now:
                _remove(root.name, meta_file.stem)
                removed += 1
    return removed


def purge_app(app_id: str) -> None:
    shutil.rmtree(_dir(app_id), ignore_errors=True)


def create(
    *,
    app_id: str,
    caller_id: str,
    action: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> SnapshotMeta:
    base = _dir(app_id)
    base.mkdir(parents=True, exist_ok=True)
    purge_expired(app_id)
    snapshot_id = uuid.uuid4().hex
    records = [dict(zip(columns, row, strict=False)) for row in rows]
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "rows.json"
        source.write_text(json.dumps(records, default=str))
        target = base / f"{snapshot_id}.parquet"
        conn = _open_duckdb(":memory:")
        try:
            conn.execute(
                f"COPY (SELECT * FROM read_json_auto(?, format='array')) TO {_literal(str(target))} (FORMAT PARQUET)",
                [str(source)],
            )
        finally:
            conn.close()
    meta = SnapshotMeta(
        id=snapshot_id,
        app_id=app_id,
        caller_id=caller_id,
        action=action,
        columns=tuple(str(c) for c in columns),
        row_count=len(records),
        created_at=time.time(),
    )
    (base / f"{snapshot_id}.json").write_text(
        json.dumps(
            {
                "id": meta.id,
                "app_id": meta.app_id,
                "caller_id": meta.caller_id,
                "action": meta.action,
                "columns": list(meta.columns),
                "row_count": meta.row_count,
                "created_at": meta.created_at,
            }
        )
    )
    return meta


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def get(app_id: str, snapshot_id: str, caller_id: str, *, now: float | None = None) -> SnapshotMeta:
    now = time.time() if now is None else now
    meta = _read_meta(_meta_path(app_id, snapshot_id))
    if meta is None or meta.caller_id != caller_id:
        raise SnapshotError("snapshot_not_found", 404)
    if meta.created_at + RETENTION_S <= now:
        _remove(app_id, snapshot_id)
        raise SnapshotError("snapshot_expired", 410)
    return meta


def _validate_sql(sql: str) -> str:
    if not isinstance(sql, str) or not sql.strip() or len(sql) > MAX_SQL_CHARS:
        raise SnapshotError("snapshot_sql_invalid", 422, {"max_chars": MAX_SQL_CHARS})
    try:
        tree = parse_view_sql(sql)
    except ViewsError as exc:
        raise SnapshotError("snapshot_sql_invalid", 422, {"reason": exc.code}) from exc
    tables = list(tree.find_all(exp.Table))
    if not tables or any(
        not isinstance(t.this, exp.Identifier) or t.name != SNAPSHOT_TABLE or t.db or t.catalog for t in tables
    ):
        raise SnapshotError("snapshot_sql_invalid", 422, {"reason": f"query only the table {SNAPSHOT_TABLE}"})
    return tree.sql(dialect="duckdb")


def query(meta: SnapshotMeta, sql: str, *, limit: int = 1000) -> dict[str, Any]:
    checked = _validate_sql(sql)
    limit = max(1, min(int(limit), HARD_MAX_ROW_LIMIT))
    path = _dir(meta.app_id) / f"{meta.id}.parquet"
    if not path.is_file():
        raise SnapshotError("snapshot_not_found", 404)
    conn = _open_duckdb(":memory:")
    timer = threading.Timer(QUERY_TIMEOUT_S, conn.interrupt)
    try:
        conn.execute(f"CREATE TABLE {quote_ident(SNAPSHOT_TABLE)} AS SELECT * FROM read_parquet({_literal(str(path))})")
        conn.execute("SET enable_external_access=false")
        conn.execute("SET lock_configuration=true")
        timer.start()
        cursor = conn.execute(f"SELECT * FROM ({checked}) AS q LIMIT {int(limit) + 1}")
        columns = [d[0] for d in cursor.description]
        fetched = cursor.fetchall()
    except duckdb.InterruptException as exc:
        raise SnapshotError("snapshot_query_timeout", 504) from exc
    except duckdb.Error as exc:
        raise SnapshotError("snapshot_sql_failed", 422, {"message": str(exc)[:200]}) from exc
    finally:
        timer.cancel()
        conn.close()
    return {"columns": columns, "fetched": fetched[:limit], "truncated": len(fetched) > limit, "limit": limit}
