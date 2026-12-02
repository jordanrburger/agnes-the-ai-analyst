from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Any, Callable, Iterable

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

logger = logging.getLogger(__name__)

DEFAULT_REMOTE_MAX_ROWS = 800_000
SMALL_READ_MAX_ROWS = 100_000
_KNOWN_TTL_S = 300.0
_UNKNOWN_TTL_S = 60.0

_cache: dict[tuple[str, str], tuple[float, int | None]] = {}
_cache_lock = threading.Lock()

_BLOCKING_NODES: tuple[type[exp.Expression], ...] = (
    exp.Where,
    exp.Group,
    exp.Having,
    exp.Order,
    exp.Distinct,
    exp.Qualify,
    exp.Join,
    exp.Window,
    exp.AggFunc,
    exp.Subquery,
    exp.With,
    exp.Lateral,
    exp.Pivot,
    exp.TableSample,
    exp.Unnest,
)


def remote_max_rows() -> int:
    from app.instance_config import get_value

    raw = get_value("data_source", "keboola", "remote_max_rows", default=DEFAULT_REMOTE_MAX_ROWS)
    if isinstance(raw, bool):
        return DEFAULT_REMOTE_MAX_ROWS
    try:
        return int(raw) if raw is not None else DEFAULT_REMOTE_MAX_ROWS
    except (TypeError, ValueError):
        return DEFAULT_REMOTE_MAX_ROWS


def _parse(sql: str) -> exp.Expression | None:
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except SqlglotError:
        return None
    if len(statements) != 1 or statements[0] is None:
        return None
    return statements[0]


def _row_matches_relation(row: dict, relation: Any, view_names: set[str], default_catalog: str) -> bool:
    from connectors.keboola.remote_attach import alias_for_connection
    from connectors.keboola.storage_api import normalize_source_table

    catalog, schema, name = relation.catalog, relation.schema, relation.name
    if (not catalog and (not schema or schema in ("main", default_catalog))) or (
        catalog == default_catalog and schema == "main"
    ):
        return name in view_names
    if catalog != alias_for_connection(row.get("connection_id")).lower():
        return False
    bucket = (row.get("bucket") or "").lower()
    bare = normalize_source_table(bucket, (row.get("source_table") or "").lower())
    return schema == bucket and name == bare


def referenced_keboola_remote_rows(
    sql: str,
    rows: Iterable[dict],
    allowed: Iterable[str] | None,
    default_catalog: str = "analytics",
) -> list[dict]:
    from src.registry_view_name import view_name_for_registry_row
    from src.sql_gate.parse import Refusal, parse_sql
    from src.sql_length import max_inspected_sql_bytes

    granted = None if allowed is None else set(allowed)
    candidates = [
        r
        for r in rows
        if (r.get("source_type") or "") == "keboola"
        and (r.get("query_mode") or "") == "remote"
        and (granted is None or r.get("id") in granted)
    ]
    if not candidates:
        return []
    parsed = parse_sql(sql, max_bytes=max_inspected_sql_bytes())
    if isinstance(parsed, Refusal):
        return []
    hits: list[dict] = []
    for row in candidates:
        view_names = {view_name_for_registry_row(row).lower()}
        if any(_row_matches_relation(row, rel, view_names, default_catalog) for rel in parsed.relations):
            hits.append(row)
    return hits


def reads_few_rows(ast: exp.Expression) -> bool:
    if not isinstance(ast, exp.Select):
        return False
    if len(list(ast.find_all(exp.Select))) != 1 or len(list(ast.find_all(exp.Table))) != 1:
        return False
    if any(ast.find(node) is not None for node in _BLOCKING_NODES):
        return False
    limit = ast.args.get("limit")
    if not isinstance(limit, exp.Limit):
        return False
    count = limit.expression
    if not isinstance(count, exp.Literal) or count.is_string or not count.name.isdigit():
        return False
    total = int(count.name)
    offset = ast.args.get("offset")
    if offset is not None:
        shift = getattr(offset, "expression", None)
        if not isinstance(shift, exp.Literal) or shift.is_string or not shift.name.isdigit():
            return False
        total += int(shift.name)
    return total <= SMALL_READ_MAX_ROWS


def _fetch_rows_count(row: dict) -> int | None:
    from app.api.sync import _resolve_keboola_credentials
    from connectors.keboola.size_probe import full_table_id
    from connectors.keboola.storage_api import KeboolaStorageClient, _coerce_rows_count

    table_id = full_table_id(row)
    if not table_id:
        return None
    try:
        url, token = _resolve_keboola_credentials(row.get("connection_id"))
    except Exception:  # noqa: BLE001
        return None
    key = (f"{url}|{hashlib.sha256(token.encode()).hexdigest()[:16]}", table_id)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
    if hit is not None and hit[0] > now:
        return hit[1]
    rows: int | None = None
    try:
        info = KeboolaStorageClient(url=url, token=token).get_table_info(table_id)
        rows = _coerce_rows_count(info.get("rowsCount")) if isinstance(info, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("keboola remote row-count lookup failed (%s); not refusing", type(exc).__name__)
    ttl = _KNOWN_TTL_S if rows is not None else _UNKNOWN_TTL_S
    with _cache_lock:
        _cache[key] = (now + ttl, rows)
    return rows


def scan_refusal(
    sql: str,
    registry_rows: Iterable[dict],
    allowed: Iterable[str] | None = None,
    default_catalog: str = "analytics",
    *,
    count_rows: Callable[[dict], int | None] = _fetch_rows_count,
) -> dict[str, Any] | None:
    limit = remote_max_rows()
    if limit <= 0:
        return None
    ast = _parse(sql)
    referenced = referenced_keboola_remote_rows(sql, registry_rows, allowed, default_catalog)
    if not referenced or (ast is not None and reads_few_rows(ast)):
        return None
    too_big: list[dict[str, Any]] = []
    for row in referenced:
        rows = count_rows(row)
        if rows is not None and rows > limit:
            too_big.append({"table": row.get("name") or row.get("id"), "rows": rows})
    if not too_big:
        return None
    largest = max(too_big, key=lambda t: t["rows"])
    return {
        "reason": "remote_scan_too_many_rows",
        "engine": "keboola",
        "rows": largest["rows"],
        "limit_rows": limit,
        "tables": [t["table"] for t in too_big],
        "suggestion": (
            f"Table {largest['table']} has {largest['rows']:,} rows and a Live (remote) Keboola table is read "
            f"in full before the query runs, so a statement on more than {limit:,} rows would time out, "
            "whatever its filter. Filters and aggregates do not make it smaller. "
            "Ask an admin to register the table as materialized with a date window, which syncs only recent rows "
            f"to a local copy, or add a plain `LIMIT` of at most {SMALL_READ_MAX_ROWS:,} "
            "(no WHERE, ORDER BY, join or aggregate) to peek at it."
        ),
    }
