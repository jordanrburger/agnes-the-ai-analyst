from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import duckdb

from app.api.access_policy_http import assert_no_empty_policy_mapping
from app.services.usage_stats import period_start
from connectors.claude_enterprise.extractor import SOURCE_TABLES
from src.access_policy import PolicyError, assert_unique_output_columns, catalog_relation_sql, policied_relation
from src.db import get_analytics_db_readonly
from src.rbac import can_access_table
from src.repositories import table_registry_repo

logger = logging.getLogger(__name__)

SOURCE_TYPE = "claude_enterprise"
USAGE_SOURCE_TABLE, ENGAGEMENT_SOURCE_TABLE = SOURCE_TABLES
OTEL_PRODUCT = "claude_code"
SEAT_USERS = "actor_type = 'user_actor'"
ENGAGEMENT_METRICS = (
    "chat_messages",
    "unified_chat_messages",
    "cowork_sessions",
    "unified_cowork_sessions",
    "cowork_messages",
    "office_messages",
    "design_messages",
    "claude_code_sessions",
    "claude_code_commits",
    "claude_code_pull_requests",
)
SCOPE_COLUMNS = ("date", "user_id", "email", "fetched_at")
USAGE_COLUMNS = (*SCOPE_COLUMNS, "actor_type", "product", "total_tokens", "requests")
ENGAGEMENT_COLUMNS = (*SCOPE_COLUMNS, *ENGAGEMENT_METRICS)


def read_claude_enterprise_activity(user: dict, period_days: int, conn: duckdb.DuckDBPyConnection) -> dict:
    rows = table_registry_repo().list_by_source(SOURCE_TYPE)
    usage_row = _granted(rows, USAGE_SOURCE_TABLE, user, conn)
    engagement_row = _granted(rows, ENGAGEMENT_SOURCE_TABLE, user, conn)
    found: dict[str, Any] = {"usage": None, "engagement": None, "table_ids": []}
    if usage_row is None and engagement_row is None:
        return found
    params = {"since": period_start(period_days).date(), "me": str(user.get("email") or "").lower()}
    analytics = get_analytics_db_readonly()
    try:
        for key, row, read in (("usage", usage_row, _usage), ("engagement", engagement_row, _engagement)):
            if row is None:
                continue
            found[key] = read(analytics, row, user, params)
            if found[key] is not None:
                found["table_ids"].append(row["id"])
    finally:
        analytics.close()
    return found


def _granted(rows: list[dict], source_table: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict | None:
    return next(
        (row for row in rows if row.get("source_table") == source_table and can_access_table(user, row["id"], conn)),
        None,
    )


def _governed_source(
    analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, columns: tuple[str, ...]
) -> tuple[str, dict] | None:
    relation = policied_relation(row["id"], user)
    synced = analytics.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_name = ?", [relation.view_name]
    ).fetchall()
    if not synced:
        return None
    if relation.policied:
        assert_no_empty_policy_mapping(table_id=relation.table_id, row=row)
    source = f"({catalog_relation_sql(relation)})"
    try:
        described = analytics.execute(f"DESCRIBE {source}", relation.params).fetchall()
    except duckdb.Error as exc:
        if relation.policied:
            raise PolicyError(relation.table_id) from exc
        raise
    names = [column[0] for column in described]
    assert_unique_output_columns(names, relation.table_id)
    missing = sorted(set(columns) - set(names))
    if missing:
        logger.warning("claude enterprise section left out: %s has no %s for this reader", row["id"], missing)
        return None
    return source, relation.params


def _scope(
    analytics: duckdb.DuckDBPyConnection,
    source: str,
    bound: dict,
    params: dict,
    where: str,
    sums: tuple[str, ...] = (),
) -> tuple[dict, list]:
    selects = (
        'min("date")',
        'max("date")',
        "max(epoch(fetched_at))",
        'count(DISTINCT user_id) FILTER (WHERE "date" >= $since)',
        'count(DISTINCT user_id) FILTER (WHERE "date" >= $since AND email IS DISTINCT FROM $me)',
        *(f'sum({column}) FILTER (WHERE "date" >= $since)' for column in sums),
    )
    first_day, last_day, fetched_at, people, others, *totals = analytics.execute(
        f"SELECT {', '.join(selects)} FROM {source} WHERE {where}", {**bound, **params}
    ).fetchall()[0]
    scope = {
        "people": people,
        "only_you": others == 0,
        "first_day": first_day.isoformat() if first_day else None,
        "last_day": last_day.isoformat() if last_day else None,
        "fetched_at": None if fetched_at is None else datetime.fromtimestamp(fetched_at, UTC).isoformat(),
    }
    return scope, totals


def _usage(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict | None:
    governed = _governed_source(analytics, row, user, USAGE_COLUMNS)
    if governed is None:
        return None
    source, bound = governed
    products = analytics.execute(
        "SELECT product, coalesce(sum(total_tokens), 0), coalesce(sum(requests), 0) "
        f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since GROUP BY product ORDER BY 2 DESC, product',
        {**bound, "since": params["since"]},
    ).fetchall()
    scope, _ = _scope(analytics, source, bound, params, SEAT_USERS)
    return {
        **scope,
        "tokens_outside_claude_code": sum(tokens for product, tokens, _ in products if product != OTEL_PRODUCT),
        "products": [
            {"product": product, "tokens": tokens, "requests": requests, "counted_by_otel": product == OTEL_PRODUCT}
            for product, tokens, requests in products
        ],
    }


def _engagement(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict | None:
    governed = _governed_source(analytics, row, user, ENGAGEMENT_COLUMNS)
    if governed is None:
        return None
    source, bound = governed
    scope, totals = _scope(analytics, source, bound, params, "TRUE", ENGAGEMENT_METRICS)
    return {
        **scope,
        "counts": [
            {"metric": metric, "value": value}
            for metric, value in zip(ENGAGEMENT_METRICS, totals, strict=True)
            if value
        ],
    }
