from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import duckdb
from sqlglot import exp

from src.data_apps.views import HARD_MAX_ROW_LIMIT, ViewsError, parse_view_sql
from src.sql_ident import quote_ident

DEFAULT_FRESH_HOURS = 8
DEFAULT_KEEP_DAYS = 7
REFRESH_AT_FRACTION = 0.75
SNAPSHOT_TABLE = "snapshot"
QUERY_TIMEOUT_S = 15
MAX_SQL_CHARS = 20000
_ID_CHARS = frozenset("0123456789abcdef")


def _bounded(key: str, default: int, low: int, high: int) -> int:
    from app.instance_config import get_value

    raw = get_value("data_apps", key, default=default)
    if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
        return default
    return raw


def fresh_ttl_s() -> int:
    return _bounded("agent_snapshot_ttl_hours", DEFAULT_FRESH_HOURS, 1, 168) * 3600


def keep_s() -> int:
    return _bounded("agent_snapshot_keep_days", DEFAULT_KEEP_DAYS, 1, 90) * 86400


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
    key: str
    columns: tuple[str, ...]
    row_count: int
    created_at: float
    fresh_until: float
    params: Mapping[str, Any]
    last_used_at: float

    def public(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        return {
            "id": self.id,
            "table": SNAPSHOT_TABLE,
            "columns": list(self.columns),
            "row_count": self.row_count,
            "created_at": _iso(self.created_at),
            "age_seconds": max(0, int(now - self.created_at)),
            "fresh_until": _iso(self.fresh_until),
            "fresh": self.fresh_until > now,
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


def request_key(action: str, parameters: Mapping[str, Any]) -> str:
    raw = json.dumps({"a": action, "p": dict(parameters)}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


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
            key=data["key"],
            columns=tuple(data["columns"]),
            row_count=int(data["row_count"]),
            created_at=float(data["created_at"]),
            fresh_until=float(data["fresh_until"]),
            params=dict(data.get("params") or {}),
            last_used_at=float(data.get("last_used_at") or data["created_at"]),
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
            if meta is None or meta.created_at + keep_s() <= now:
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
    key: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    params: Mapping[str, Any] | None = None,
    ttl_s: int | None = None,
    last_used_at: float | None = None,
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
        conn = duckdb.connect(":memory:")
        try:
            conn.execute(
                f"COPY (SELECT * FROM read_json_auto(?, format='array')) TO {_literal(str(target))} (FORMAT PARQUET)",
                [str(source)],
            )
        finally:
            conn.close()
    now = time.time()
    ttl_s = fresh_ttl_s() if ttl_s is None else ttl_s
    meta = SnapshotMeta(
        id=snapshot_id,
        app_id=app_id,
        caller_id=caller_id,
        action=action,
        key=key,
        columns=tuple(str(c) for c in columns),
        row_count=len(records),
        created_at=now,
        fresh_until=now + ttl_s,
        params=dict(params or {}),
        last_used_at=now if last_used_at is None else last_used_at,
    )
    _write_meta(meta)
    for older in _matching(app_id, caller_id, key):
        if older.id != snapshot_id:
            _remove(app_id, older.id)
    return meta


def _write_meta(meta: SnapshotMeta) -> None:
    (_dir(meta.app_id) / f"{meta.id}.json").write_text(
        json.dumps(
            {
                "id": meta.id,
                "app_id": meta.app_id,
                "caller_id": meta.caller_id,
                "action": meta.action,
                "key": meta.key,
                "columns": list(meta.columns),
                "row_count": meta.row_count,
                "created_at": meta.created_at,
                "fresh_until": meta.fresh_until,
                "params": dict(meta.params),
                "last_used_at": meta.last_used_at,
            },
            default=str,
        )
    )


def _matching(app_id: str, caller_id: str, key: str) -> list[SnapshotMeta]:
    root = _dir(app_id)
    if not root.is_dir():
        return []
    metas = (_read_meta(f) for f in root.glob("*.json"))
    return [m for m in metas if m and m.caller_id == caller_id and m.key == key]


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def find_latest(app_id: str, caller_id: str, key: str, *, now: float | None = None) -> SnapshotMeta | None:
    now = time.time() if now is None else now
    usable = [m for m in _matching(app_id, caller_id, key) if m.created_at + keep_s() > now]
    return max(usable, key=lambda m: m.created_at, default=None)


def touch(meta: SnapshotMeta, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    try:
        _write_meta(replace(meta, last_used_at=now))
    except OSError:
        pass


def get(app_id: str, snapshot_id: str, caller_id: str, *, now: float | None = None) -> SnapshotMeta:
    now = time.time() if now is None else now
    meta = _read_meta(_meta_path(app_id, snapshot_id))
    if meta is None or meta.caller_id != caller_id:
        raise SnapshotError("snapshot_not_found", 404)
    if meta.created_at + keep_s() <= now:
        _remove(app_id, snapshot_id)
        raise SnapshotError("snapshot_expired", 410)
    touch(meta, now=now)
    return meta


def due_for_refresh(*, now: float | None = None) -> list[SnapshotMeta]:
    now = time.time() if now is None else now
    ttl = fresh_ttl_s()
    due: list[SnapshotMeta] = []
    root = _root()
    for app_dir in root.iterdir() if root.is_dir() else []:
        if not app_dir.is_dir():
            continue
        for meta_file in app_dir.glob("*.json"):
            meta = _read_meta(meta_file)
            if meta is None or meta.created_at + keep_s() <= now:
                continue
            if now - meta.last_used_at >= keep_s():
                continue
            if now - meta.created_at >= ttl * REFRESH_AT_FRACTION:
                due.append(meta)
    return due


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
    conn = duckdb.connect(":memory:")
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
