"""Claude Enterprise Analytics extractor.

Materializes two tables into ``<output_dir>/data/<table_id>.parquet`` and registers the view in
``extract.duckdb``: daily token usage per user, product and model (``usage_daily``) and daily
engagement per user (``engagement_daily``). Each run re-pulls a trailing window because the API
revises recent figures, and keeps everything older from the existing parquet.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from connectors.bigquery.extractor import MaterializeInFlightError
from connectors.claude_enterprise.client import AnalyticsApiError, AnalyticsClient
from connectors.claude_enterprise.settings import MIN_BACKFILL_FROM
from src.duckdb_conn import _open_duckdb
from src.identifier_validation import validate_identifier
from src.parquet_publish import atomic_publish_finalize, claim_publish_temp, discard_publish_temp
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

SOURCE_TABLES = ("usage_daily", "engagement_daily")
ENGAGEMENT_LAG_DAYS = 2
MONTH_END_REVISION_DAYS = 7

_TABLE_LOCKS: dict[str, threading.Lock] = {}
_TABLE_LOCKS_MUTEX = threading.Lock()

USAGE_SCHEMA = pa.schema(
    [
        ("date", pa.date32()),
        ("actor_type", pa.string()),
        ("user_id", pa.string()),
        ("email", pa.string()),
        ("name", pa.string()),
        ("user_deleted", pa.bool_()),
        ("product", pa.string()),
        ("model", pa.string()),
        ("uncached_input_tokens", pa.int64()),
        ("cache_creation_5m_tokens", pa.int64()),
        ("cache_creation_1h_tokens", pa.int64()),
        ("cache_read_tokens", pa.int64()),
        ("output_tokens", pa.int64()),
        ("total_tokens", pa.int64()),
        ("requests", pa.int64()),
        ("web_search_requests", pa.int64()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
    ]
)

ENGAGEMENT_SCHEMA = pa.schema(
    [
        ("date", pa.date32()),
        ("user_id", pa.string()),
        ("email", pa.string()),
        ("chat_messages", pa.int64()),
        ("chat_conversations", pa.int64()),
        ("chat_projects_used", pa.int64()),
        ("claude_code_sessions", pa.int64()),
        ("claude_code_commits", pa.int64()),
        ("claude_code_pull_requests", pa.int64()),
        ("claude_code_lines_added", pa.int64()),
        ("claude_code_lines_removed", pa.int64()),
        ("cowork_sessions", pa.int64()),
        ("cowork_messages", pa.int64()),
        ("cowork_actions", pa.int64()),
        ("unified_chat_messages", pa.int64()),
        ("unified_cowork_sessions", pa.int64()),
        ("office_messages", pa.int64()),
        ("design_messages", pa.int64()),
        ("web_searches", pa.int64()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
    ]
)

_DESCRIPTIONS = {
    "usage_daily": (
        "Claude Enterprise token usage per UTC day, user, product and model. Source: Anthropic "
        "Analytics API (usage). Figures can be revised for about 7 days after month end."
    ),
    "engagement_daily": (
        "Claude Enterprise engagement per UTC day and user: chat, Claude Code, Cowork, Office and "
        "Design activity counts. Source: Anthropic Analytics API (user activity), available with a "
        "one-day lag."
    ),
}


def _table_lock(table_id: str) -> threading.Lock:
    with _TABLE_LOCKS_MUTEX:
        return _TABLE_LOCKS.setdefault(table_id, threading.Lock())


def _get(obj: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _int(value: Any) -> int | None:
    return None if value is None else int(value)


def _sum(*values: Any) -> int | None:
    present = [v for v in values if v is not None]
    return int(sum(present)) if present else None


def _usage_record(row: dict, fetched_at: datetime) -> dict:
    actor = _get(row, "group", "actor") or {}
    actor_type = actor.get("type") or _get(row, "group", "actor_type")
    email = actor.get("email_address")
    usage = row.get("usage") or {}
    return {
        "date": date.fromisoformat(str(row["starting_at"])[:10]),
        "actor_type": actor_type,
        "user_id": actor.get("user_id"),
        "email": email.strip().lower() if email else None,
        "name": actor.get("name"),
        "user_deleted": actor.get("deleted"),
        "product": _get(row, "group", "product"),
        "model": _get(row, "group", "model"),
        "uncached_input_tokens": _int(usage.get("uncached_input_tokens")),
        "cache_creation_5m_tokens": _int(_get(usage, "cache_creation", "ephemeral_5m_input_tokens")),
        "cache_creation_1h_tokens": _int(_get(usage, "cache_creation", "ephemeral_1h_input_tokens")),
        "cache_read_tokens": _int(usage.get("cache_read_input_tokens")),
        "output_tokens": _int(usage.get("output_tokens")),
        "total_tokens": _int(usage.get("total_tokens")),
        "requests": _int(usage.get("requests")),
        "web_search_requests": _int(_get(usage, "server_tool_use", "web_search_requests")),
        "fetched_at": fetched_at,
    }


def _engagement_record(row: dict, day: date, fetched_at: datetime) -> dict:
    user = row.get("user") or {}
    email = user.get("email_address")
    office = row.get("office_metrics") or {}
    return {
        "date": day,
        "user_id": user.get("id"),
        "email": email.strip().lower() if email else None,
        "chat_messages": _int(_get(row, "chat_metrics", "message_count")),
        "chat_conversations": _int(_get(row, "chat_metrics", "distinct_conversation_count")),
        "chat_projects_used": _int(_get(row, "chat_metrics", "distinct_projects_used_count")),
        "claude_code_sessions": _int(_get(row, "claude_code_metrics", "core_metrics", "distinct_session_count")),
        "claude_code_commits": _int(_get(row, "claude_code_metrics", "core_metrics", "commit_count")),
        "claude_code_pull_requests": _int(_get(row, "claude_code_metrics", "core_metrics", "pull_request_count")),
        "claude_code_lines_added": _int(
            _get(row, "claude_code_metrics", "core_metrics", "lines_of_code", "added_count")
        ),
        "claude_code_lines_removed": _int(
            _get(row, "claude_code_metrics", "core_metrics", "lines_of_code", "removed_count")
        ),
        "cowork_sessions": _int(_get(row, "cowork_metrics", "distinct_session_count")),
        "cowork_messages": _int(_get(row, "cowork_metrics", "message_count")),
        "cowork_actions": _int(_get(row, "cowork_metrics", "action_count")),
        "unified_chat_messages": _int(_get(row, "chat_cowork_unified_metrics", "chat", "message_count")),
        "unified_cowork_sessions": _int(_get(row, "chat_cowork_unified_metrics", "sessions", "distinct_session_count")),
        "office_messages": _sum(
            *(_get(office, product, "message_count") for product in ("excel", "outlook", "powerpoint", "word"))
        ),
        "design_messages": _int(_get(row, "design_metrics", "message_count")),
        "web_searches": _int(row.get("web_search_count")),
        "fetched_at": fetched_at,
    }


def refresh_start(today: date, refresh_days: int, backfill_from: date) -> date:
    """First day to re-pull on an incremental run.

    The API revises figures until about 7 days after a month ends, so early in a month the
    previous month is re-pulled whole.
    """
    start = today - timedelta(days=refresh_days)
    if today.day <= MONTH_END_REVISION_DAYS:
        start = min(start, (today.replace(day=1) - timedelta(days=1)).replace(day=1))
    return max(start, backfill_from)


def _existing_max_date(parquet_path: Path) -> date | None:
    if not parquet_path.exists():
        return None
    conn = duckdb.connect(":memory:")
    try:
        value = conn.execute("SELECT max(date) FROM read_parquet(?)", [str(parquet_path)]).fetchone()[0]
    finally:
        conn.close()
    return value


def _write_merged(
    parquet_path: Path,
    new_rows: list[dict],
    schema: pa.Schema,
    keep_before: date,
    order_by: str,
) -> tuple[int, int]:
    """Replace everything from ``keep_before`` on with ``new_rows``; keep older existing rows."""
    tmp_path = claim_publish_temp(parquet_path)
    conn = duckdb.connect(":memory:")
    try:
        columns = [name for name in schema.names]
        arrow_rows = pa.Table.from_pylist(new_rows, schema=schema) if new_rows else schema.empty_table()
        conn.register("fresh", arrow_rows)
        if parquet_path.exists():
            conn.execute(
                "CREATE TABLE kept AS SELECT * FROM read_parquet(?) WHERE date < ?",
                [str(parquet_path), keep_before],
            )
            select = (
                f"SELECT {', '.join(quote_ident(c) for c in columns)} FROM kept UNION ALL BY NAME SELECT * FROM fresh"
            )
        else:
            select = "SELECT * FROM fresh"
        safe_tmp = str(tmp_path).replace("'", "''")
        conn.execute(f"COPY (SELECT * FROM ({select}) ORDER BY {order_by}) TO '{safe_tmp}' (FORMAT PARQUET)")
    except BaseException:
        discard_publish_temp(tmp_path)
        raise
    finally:
        conn.close()
    atomic_publish_finalize(tmp_path, parquet_path)
    return _parquet_stats(parquet_path)


def _parquet_stats(parquet_path: Path) -> tuple[int, int]:
    import pyarrow.parquet as pq

    return pq.read_metadata(str(parquet_path)).num_rows, parquet_path.stat().st_size


def _ensure_meta_table(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS _meta (
            table_name   VARCHAR NOT NULL,
            description  VARCHAR,
            rows         BIGINT,
            size_bytes   BIGINT,
            extracted_at TIMESTAMP,
            query_mode   VARCHAR DEFAULT 'local'
        )"""
    )


def _persist_materialized_inner_view(
    extract_db_path: Path, table_id: str, parquet_path: Path, rows: int, size_bytes: int, description: str
) -> None:
    safe_path = str(parquet_path).replace("'", "''")
    extract_db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = _open_duckdb(str(extract_db_path), read_only=False)
    try:
        _ensure_meta_table(conn)
        conn.execute("BEGIN")
        try:
            conn.execute("DELETE FROM _meta WHERE table_name = ?", [table_id])
            conn.execute(
                "INSERT INTO _meta VALUES (?, ?, ?, ?, current_timestamp, 'materialized')",
                [table_id, description, rows, size_bytes],
            )
            conn.execute(f"CREATE OR REPLACE VIEW {quote_ident(table_id)} AS SELECT * FROM read_parquet('{safe_path}')")
            conn.execute("COMMIT")
        except duckdb.Error:
            with contextlib.suppress(duckdb.Error):
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def _fetch_usage(client: AnalyticsClient, start: date, today: date, fetched_at: datetime) -> list[dict]:
    return [_usage_record(row, fetched_at) for row in client.usage_rows(start, today + timedelta(days=1))]


def _fetch_engagement(client: AnalyticsClient, start: date, today: date, fetched_at: datetime) -> list[dict]:
    """Engagement rows for every day from ``start`` that the API already serves."""
    last_day = today - timedelta(days=ENGAGEMENT_LAG_DAYS)
    records: list[dict] = []
    day = start
    while day <= last_day:
        try:
            rows = client.user_activity_for_day(day)
        except AnalyticsApiError as exc:
            if exc.status == 400 and day >= last_day:
                logger.info("engagement for %s not available yet: %s", day, exc.detail)
                break
            raise
        records.extend(_engagement_record(row, day, fetched_at) for row in rows if row.get("user"))
        day += timedelta(days=1)
    return records


def materialize_query(
    table_id: str,
    *,
    output_dir: str,
    source_table: str | None,
    settings: dict[str, Any] | None,
    client_factory: Callable[[dict[str, Any]], AnalyticsClient] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Pull one Analytics API dataset into parquet.

    Returns ``{"rows", "size_bytes", "query_mode": "materialized", "hash"}``.
    """
    if not validate_identifier(table_id, "materialize table_id"):
        raise ValueError(f"unsafe table_id: {table_id!r}")
    if source_table not in SOURCE_TABLES:
        raise ValueError(
            f"claude_enterprise source_table must be one of {', '.join(SOURCE_TABLES)}, got {source_table!r}"
        )
    if not settings:
        raise ValueError("claude_enterprise connection is not configured: add a connection and store its API key")

    today = today or datetime.now(UTC).date()
    backfill_from = max(today - timedelta(days=int(settings["backfill_days"])), MIN_BACKFILL_FROM)
    fetched_at = datetime.now(UTC)
    out_path = Path(output_dir)
    parquet_path = out_path / "data" / f"{table_id}.parquet"
    parquet_path.parent.mkdir(parents=True, exist_ok=True)

    lock = _table_lock(table_id)
    if not lock.acquire(blocking=False):
        raise MaterializeInFlightError(table_id, layer="process")
    client = None
    try:
        client = (client_factory or (lambda s: AnalyticsClient(s["api_key"], s["base_url"])))(settings)
        existing_max = _existing_max_date(parquet_path)
        start = refresh_start(today, int(settings["refresh_days"]), backfill_from)
        if existing_max is None:
            start = backfill_from
        else:
            start = min(start, existing_max + timedelta(days=1))
        if source_table == "usage_daily":
            records = _fetch_usage(client, start, today, fetched_at)
            schema, order_by = USAGE_SCHEMA, "date, email, product, model"
        else:
            records = _fetch_engagement(client, start, today, fetched_at)
            schema, order_by = ENGAGEMENT_SCHEMA, "date, email"
        replaces_rows = existing_max is not None and existing_max >= start
        if records or not replaces_rows:
            rows, size_bytes = _write_merged(parquet_path, records, schema, start, order_by)
        else:
            logger.warning("%s: the API returned no rows from %s on, keeping the stored ones", table_id, start)
            rows, size_bytes = _parquet_stats(parquet_path)
        parquet_hash = hashlib.md5(parquet_path.read_bytes()).hexdigest()
        _persist_materialized_inner_view(
            out_path / "extract.duckdb", table_id, parquet_path, rows, size_bytes, _DESCRIPTIONS[source_table]
        )
    finally:
        if client is not None:
            client.close()
        lock.release()
    return {"rows": rows, "size_bytes": size_bytes, "query_mode": "materialized", "hash": parquet_hash}
