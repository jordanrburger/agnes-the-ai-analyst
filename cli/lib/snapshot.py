from __future__ import annotations

import hashlib
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from cli.query_hints import row_scope_note_from_header, scan_truncated_error
from cli.snapshot_meta import (
    SnapshotMeta,
    delete_snapshot,
    read_meta,
    snapshot_lock,
    write_meta,
)
from cli.snapshot_meta import list_snapshots as _list_snapshot_metas
from cli.v2_client import V2ClientError
from src.sql_ident import quote_ident

DEFAULT_POLICIED_TTL = "4h"
DEFAULT_SERVER_ONLY_TTL = "24h"

Emit = Callable[[str, bool], None]


class SnapshotError(Exception):
    def __init__(self, message: str, *, code: str = "snapshot_error", exit_code: int = 1, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.exit_code = exit_code
        self.hint = hint


@dataclass
class SnapshotResult:
    name: str
    rows: int = 0
    bytes_local: int = 0
    estimated_scan_bytes: int | None = None
    created: bool = False
    warnings: list[str] = field(default_factory=list)
    estimate: dict | None = None
    expires_at: str | None = None


def parse_duration(s: str) -> timedelta:
    s = s.strip().lower()
    if s.endswith("d"):
        return timedelta(days=int(s[:-1]))
    if s.endswith("h"):
        return timedelta(hours=int(s[:-1]))
    if s.endswith("m"):
        return timedelta(minutes=int(s[:-1]))
    raise ValueError(f"unknown duration: {s!r}")


def exit_code_for(e: V2ClientError) -> int:
    if e.status_code == 400:
        return 2
    if e.status_code == 401:
        return 7
    if e.status_code == 403:
        return 8
    if e.status_code == 404:
        return 8
    if e.status_code == 429:
        return 3
    if e.status_code >= 500:
        return 5
    return 9


def format_estimate_lines(d: dict) -> list[str]:
    engine = d.get("engine") or "bigquery"
    lines = [f"  engine:                 {engine:>15}"]
    scan_bytes = d.get("estimated_scan_bytes")
    if scan_bytes is None:
        lines.append(f"  estimated_scan_bytes:   {'n/a':>15}  ({engine} cannot price a statement before running it)")
    else:
        lines.append(f"  estimated_scan_bytes:   {scan_bytes:>15,} bytes")
    result_rows = d.get("estimated_result_rows")
    if result_rows is None:
        lines.append(f"  estimated_result_rows:  {'unknown':>15}")
    else:
        lines.append(f"  estimated_result_rows:  {result_rows:>15,}")
    result_bytes = d.get("estimated_result_bytes")
    if result_bytes is None:
        lines.append(f"  estimated_result_bytes: {'unknown':>15}")
    else:
        lines.append(f"  estimated_result_bytes: {result_bytes:>15,} bytes")
    cost = d.get("bq_cost_estimate_usd")
    if cost is not None:
        lines.append(f"  bq_cost_estimate_usd:   $ {cost:.4f}")
    return lines


def fetch_shape_warnings(
    *,
    select: str | None,
    where: str | None,
    limit: int | None,
    from_query: str | None,
) -> list[str]:
    if from_query is not None:
        return []

    warnings: list[str] = []

    columns = [c.strip() for c in (select or "").split(",") if c.strip()]
    if not columns or any(c == "*" for c in columns):
        warnings.append(
            "no explicit --select: list specific columns instead of an implicit "
            "SELECT * (cheaper, and safe against wide/changing remote schemas)."
        )

    if not where and not limit:
        warnings.append(
            "unbounded remote fetch: add a --where predicate, or pass --limit, "
            "so the scan does not pull the whole table."
        )

    return warnings


def _local_db(workspace: Path) -> Path:
    return workspace / "user" / "duckdb" / "analytics.duckdb"


def snapshot_dir(workspace: Path) -> Path:
    return workspace / "user" / "snapshots"


_SAFE_NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}")


def is_safe_name(name: str) -> bool:
    return isinstance(name, str) and _SAFE_NAME.fullmatch(name) is not None


def with_refusal_hint(e: V2ClientError, hints: dict[str, str] | None) -> V2ClientError:
    body = e.body if isinstance(e.body, dict) else {}
    detail = body.get("detail")
    if not hints or not isinstance(detail, dict) or detail.get("reason") not in hints:
        return e
    return V2ClientError(
        status_code=e.status_code,
        body={**body, "detail": {**detail, "hint": hints[detail["reason"]]}},
    )


def create_snapshot_core(
    *,
    table_id: str,
    workspace: Path,
    emit: Emit,
    post_json: Callable[[str, dict], Any],
    post_arrow: Callable[[str, dict], tuple[Any, Any]],
    select: str | list[str] | None = None,
    where: str | None = None,
    limit: int | None = None,
    order_by: str | None = None,
    as_name: str | None = None,
    estimate: bool = False,
    no_estimate: bool = False,
    force: bool = False,
    from_query: str | None = None,
    ttl: str | None = None,
    quiet: bool = False,
    open_db: Callable[..., Any] | None = None,
    refusal_hints: dict[str, str] | None = None,
) -> SnapshotResult:
    import pyarrow.parquet as pq

    from src.parquet_publish import atomic_publish

    if open_db is None:
        from src.duckdb_conn import _open_duckdb as open_db

    if isinstance(select, list):
        select = ",".join(select)
    name = as_name or table_id

    if from_query is not None and any(x is not None for x in (select, where, order_by, limit)):
        raise SnapshotError(
            "Error: --from-query is mutually exclusive with --select/--where/--order-by/--limit.",
            code="invalid_arguments",
            exit_code=2,
        )

    if ttl is not None and ttl.strip().lower() != "none":
        try:
            parse_duration(ttl)
        except ValueError as exc:
            raise SnapshotError(
                f"Error: invalid --ttl {ttl!r}. Use a duration like 7d, 24h, or 90m.",
                code="invalid_ttl",
                exit_code=2,
                hint="Use a duration like 7d, 24h, or 90m, or 'none'.",
            ) from exc
    if not is_safe_name(name):
        raise SnapshotError(
            f"Error: snapshot name {name!r} is not a safe identifier. "
            f"Use letters, digits, and underscores; must start with a letter "
            f"or underscore; max 64 characters.",
            code="invalid_name",
            exit_code=2,
        )

    local_db = _local_db(workspace)
    if not estimate and not local_db.exists():
        raise SnapshotError(
            "Local DuckDB not found. Run: agnes pull first.",
            code="local_db_missing",
            exit_code=1,
            hint="Run the `pull` tool (agnes pull) first.",
        )

    snap_dir = snapshot_dir(workspace)
    snap_dir.mkdir(parents=True, exist_ok=True)

    req: dict[str, Any] = {"table_id": table_id}
    if from_query is not None:
        req["from_query"] = from_query
        req["as"] = name
        no_estimate = not estimate
    else:
        if select:
            req["select"] = [c.strip() for c in select.split(",") if c.strip()]
        if where:
            req["where"] = where
        if limit:
            req["limit"] = int(limit)
        if order_by:
            req["order_by"] = [c.strip() for c in order_by.split(",") if c.strip()]

    est = None
    if not no_estimate:
        try:
            est = post_json("/api/v2/scan/estimate", req)
        except V2ClientError as e:
            detail = str(e)
            message = detail if detail.startswith("Error:") else f"Error: estimate failed: {detail}"
            raise SnapshotError(message, code="estimate_failed", exit_code=exit_code_for(e)) from e
        except httpx.HTTPError as e:
            raise SnapshotError(
                f"Error: could not reach server ({e.__class__.__name__}). "
                f"Run `agnes init --server-url <url> --token-file <path>` first.",
                code="server_unreachable",
                exit_code=7,
            ) from e
        emit(f"Estimate for {table_id}:", False)
        for line in format_estimate_lines(est):
            emit(line, False)
    if estimate:
        scan = (est or {}).get("estimated_scan_bytes")
        return SnapshotResult(name=name, estimated_scan_bytes=scan, created=False, estimate=est)

    for _warning in fetch_shape_warnings(select=select, where=where, limit=limit, from_query=from_query):
        emit(f"Warning: {_warning}", True)

    if not force and read_meta(snap_dir, name) is not None:
        existing = read_meta(snap_dir, name)
        raise SnapshotError(
            f"Error: snapshot {name!r} already exists "
            f"(fetched {existing.fetched_at}, {existing.rows:,} rows). "
            f"Pass --force to overwrite, or 'agnes snapshot refresh {name}' to update in place.",
            code="snapshot_exists",
            exit_code=6,
            hint=f"Use another `as_name`, or `snapshot_drop` {name!r} first.",
        )

    try:
        table, resp_headers = post_arrow("/api/v2/scan", req)
    except V2ClientError as e:
        raise SnapshotError(
            f"Error: fetch failed: {with_refusal_hint(e, refusal_hints)}",
            code="fetch_failed",
            exit_code=exit_code_for(e),
        ) from e
    if resp_headers.get("X-Agnes-Scan-Truncated"):
        raise SnapshotError(
            f"Error: {scan_truncated_error(name)}",
            code="scan_truncated",
            exit_code=2,
            hint="Narrow the shape with `select`/`where`.",
        )
    policy_fingerprint_header = resp_headers.get("X-Agnes-Policy-Fingerprint") or None
    policy_table_id_header = resp_headers.get("X-Agnes-Policy-Table-Id") or None
    scope_note = row_scope_note_from_header(resp_headers.get("X-Agnes-Row-Scope"))
    if scope_note:
        emit(scope_note, True)

    parquet_path = snap_dir / f"{name}.parquet"
    with snapshot_lock(snap_dir):
        if not force and read_meta(snap_dir, name) is not None:
            existing = read_meta(snap_dir, name)
            raise SnapshotError(
                f"Error: snapshot {name!r} was created by a concurrent "
                f"`agnes snapshot create` (fetched {existing.fetched_at}, "
                f"{existing.rows:,} rows). Pass --force to overwrite.",
                code="snapshot_exists",
                exit_code=6,
                hint=f"Use another `as_name`, or `snapshot_drop` {name!r} first.",
            )
        with atomic_publish(parquet_path) as staged:
            pq.write_table(table, staged)
        local_db.parent.mkdir(parents=True, exist_ok=True)
        conn = open_db(str(local_db))
        try:
            safe_path = str(parquet_path).replace("'", "''")
            conn.execute(f"CREATE OR REPLACE VIEW {quote_ident(name)} AS SELECT * FROM read_parquet('{safe_path}')")
        finally:
            conn.close()

        result_hash = hashlib.md5(parquet_path.read_bytes()[:1_000_000]).hexdigest()
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        if ttl is not None and ttl.strip().lower() == "none":
            effective_ttl = None
        elif ttl is None and policy_fingerprint_header:
            effective_ttl = DEFAULT_POLICIED_TTL
            emit(
                f"Note: policied table, no --ttl given — defaulting to {DEFAULT_POLICIED_TTL} "
                "(pass --ttl none to keep this snapshot indefinitely).",
                True,
            )
        elif ttl is None and resp_headers.get("X-Agnes-Server-Only"):
            effective_ttl = DEFAULT_SERVER_ONLY_TTL
            emit(
                f"Note: server_only table, no --ttl given; defaulting to {DEFAULT_SERVER_ONLY_TTL} "
                "(pass --ttl none to keep this snapshot indefinitely).",
                True,
            )
        else:
            effective_ttl = ttl
        expires_at = (now_dt + parse_duration(effective_ttl)).isoformat() if effective_ttl else None
        meta = SnapshotMeta(
            name=name,
            table_id=table_id,
            select=req.get("select"),
            where=req.get("where"),
            limit=req.get("limit"),
            order_by=req.get("order_by"),
            fetched_at=now,
            effective_as_of=now,
            rows=int(table.num_rows),
            bytes_local=parquet_path.stat().st_size,
            estimated_scan_bytes_at_fetch=int((est or {}).get("estimated_scan_bytes") or 0),
            result_hash_md5=result_hash,
            expires_at=expires_at,
            policy_fingerprint=policy_fingerprint_header,
            policy_table_id=policy_table_id_header,
            from_query=from_query,
        )
        write_meta(snap_dir, meta)

    if expires_at:
        emit(f"Fetched {table.num_rows:,} rows -> {name} (expires {expires_at})", quiet)
    else:
        emit(f"Fetched {table.num_rows:,} rows -> {name}", quiet)
    return SnapshotResult(
        name=name,
        rows=int(table.num_rows),
        bytes_local=meta.bytes_local,
        estimated_scan_bytes=(est or {}).get("estimated_scan_bytes"),
        created=True,
        estimate=est,
        expires_at=expires_at,
    )


def create_snapshot(
    table_id: str,
    *,
    select: list[str] | None = None,
    where: str | None = None,
    limit: int | None = None,
    as_name: str | None = None,
    ttl: str | None = None,
    estimate: bool = False,
    workspace: Path,
) -> SnapshotResult:
    from cli import v2_client

    lines: list[str] = []

    def emit(text: str, err: bool) -> None:
        if err:
            lines.append(text)

    result = create_snapshot_core(
        table_id=table_id,
        workspace=workspace,
        emit=emit,
        post_json=v2_client.api_post_json,
        post_arrow=v2_client.api_post_arrow_with_headers,
        select=select,
        where=where,
        limit=limit,
        as_name=as_name,
        ttl=ttl,
        estimate=estimate,
    )
    result.warnings = lines
    return result


def list_snapshots(workspace: Path) -> list[dict]:
    return [
        {
            "name": m.name,
            "table_id": m.table_id,
            "rows": m.rows,
            "bytes": m.bytes_local,
            "created_at": m.fetched_at,
            "expires_at": m.expires_at,
            "where": m.where,
        }
        for m in sorted(_list_snapshot_metas(snapshot_dir(workspace)), key=lambda x: x.name)
    ]


def view_reads_snapshot(view_sql: str, name: str) -> bool:
    return re.search(rf"user[\\/]+snapshots[\\/]+{re.escape(name)}\.parquet", view_sql, re.IGNORECASE) is not None


def drop_snapshot_views(workspace: Path, names: list[str], *, open_db: Callable[..., Any] | None = None) -> None:
    local_db = _local_db(workspace)
    if not names or not local_db.exists():
        return
    if open_db is None:
        from src.duckdb_conn import _open_duckdb as open_db

    conn = open_db(str(local_db))
    try:
        for name in names:
            row = conn.execute(
                "SELECT sql FROM duckdb_views() WHERE NOT internal AND schema_name = 'main' "
                "AND database_name = current_database() AND lower(view_name) = lower(?)",
                [name],
            ).fetchone()
            if row and view_reads_snapshot(row[0] or "", name):
                conn.execute(f"DROP VIEW IF EXISTS {quote_ident(name)}")
    finally:
        conn.close()


def drop_snapshot(workspace: Path, name: str, *, open_db: Callable[..., Any] | None = None) -> bool:
    if open_db is None:
        from src.duckdb_conn import _open_duckdb as open_db

    snap_dir = snapshot_dir(workspace)
    if not is_safe_name(name) or read_meta(snap_dir, name) is None:
        return False
    with snapshot_lock(snap_dir):
        delete_snapshot(snap_dir, name)
        local_db = _local_db(workspace)
        if local_db.exists():
            conn = open_db(str(local_db))
            try:
                conn.execute(f"DROP VIEW IF EXISTS {quote_ident(name)}")
            finally:
                conn.close()
    return True


def disk_info(workspace: Path, *, quota_gb: int) -> dict:
    snap_dir = snapshot_dir(workspace)
    used = sum(p.stat().st_size for p in snap_dir.rglob("*") if p.is_file()) if snap_dir.exists() else 0
    count = len(list(snap_dir.glob("*.parquet"))) if snap_dir.exists() else 0
    free = shutil.disk_usage(snap_dir if snap_dir.exists() else workspace).free
    return {
        "snapshots_dir": str(snap_dir),
        "used_bytes": used,
        "snapshot_count": count,
        "free_bytes": free,
        "quota_gb": quota_gb,
    }
