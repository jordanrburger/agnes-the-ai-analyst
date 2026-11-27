from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import duckdb

from app.api.access_policy_http import assert_no_empty_policy_mapping
from app.services.usage_stats import period_start
from src.access_policy import assert_unique_output_columns, policied_from_sql, policied_relation
from src.db import get_analytics_db_readonly
from src.rbac import can_access_table
from src.repositories import table_registry_repo
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

SOURCE_TYPE = "claude_enterprise"
USAGE_SOURCE_TABLE = "usage_daily"
ENGAGEMENT_SOURCE_TABLE = "engagement_daily"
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
            try:
                found[key] = read(analytics, row, user, params)
            except (duckdb.CatalogException, duckdb.BinderException):
                logger.warning("claude enterprise section left out: cannot read %s", row["id"], exc_info=True)
                continue
            found["table_ids"].append(row["id"])
    finally:
        analytics.close()
    return found


def _granted(rows: list[dict], source_table: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict | None:
    return next(
        (row for row in rows if row.get("source_table") == source_table and can_access_table(user, row["id"], conn)),
        None,
    )


def _governed_source(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict) -> tuple[str, dict]:
    relation = policied_relation(row["id"], user)
    if not relation.policied:
        return quote_ident(relation.view_name), {}
    assert_no_empty_policy_mapping(table_id=relation.table_id, row=row)
    source = policied_from_sql(relation, table_name=row["name"], source_sql=quote_ident(relation.view_name))
    described = analytics.execute(f"DESCRIBE {source}", relation.params).fetchall()
    assert_unique_output_columns([column[0] for column in described], relation.table_id)
    return source, relation.params


def _scope(analytics: duckdb.DuckDBPyConnection, source: str, bound: dict, params: dict, where: str) -> dict:
    first_day, last_day, fetched_at = analytics.execute(
        f'SELECT min("date"), max("date"), max(epoch(fetched_at)) FROM {source} WHERE {where}', bound
    ).fetchall()[0]
    people, others = analytics.execute(
        "SELECT count(DISTINCT user_id), count(DISTINCT user_id) FILTER (WHERE email IS DISTINCT FROM $me) "
        f'FROM {source} WHERE {where} AND "date" >= $since',
        {**bound, **params},
    ).fetchall()[0]
    return {
        "people": people,
        "only_you": others == 0,
        "first_day": first_day.isoformat() if first_day else None,
        "last_day": last_day.isoformat() if last_day else None,
        "fetched_at": None if fetched_at is None else datetime.fromtimestamp(fetched_at, UTC).isoformat(),
    }


def _usage(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict:
    source, bound = _governed_source(analytics, row, user)
    products = analytics.execute(
        "SELECT product, coalesce(sum(total_tokens), 0), coalesce(sum(requests), 0) "
        f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since GROUP BY product ORDER BY 2 DESC, product',
        {**bound, "since": params["since"]},
    ).fetchall()
    return {
        **_scope(analytics, source, bound, params, SEAT_USERS),
        "tokens_outside_claude_code": sum(tokens for product, tokens, _ in products if product != OTEL_PRODUCT),
        "products": [
            {"product": product, "tokens": tokens, "requests": requests, "counted_by_otel": product == OTEL_PRODUCT}
            for product, tokens, requests in products
        ],
    }


def _engagement(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict:
    source, bound = _governed_source(analytics, row, user)
    totals = analytics.execute(
        f'SELECT {", ".join(f"sum({metric})" for metric in ENGAGEMENT_METRICS)} FROM {source} WHERE "date" >= $since',
        {**bound, "since": params["since"]},
    ).fetchall()[0]
    return {
        **_scope(analytics, source, bound, params, "TRUE"),
        "counts": [
            {"metric": metric, "value": value}
            for metric, value in zip(ENGAGEMENT_METRICS, totals, strict=True)
            if value
        ],
    }
