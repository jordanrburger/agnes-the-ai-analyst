from __future__ import annotations

import logging
import re
from datetime import UTC
from typing import Any

import duckdb

from app.api.access_policy_http import assert_no_empty_policy_mapping
from app.services.usage_stats import period_start
from connectors.claude_enterprise.extractor import SOURCE_TABLES
from src.access_policy import PolicyError, assert_unique_output_columns, catalog_relation_sql, policied_relation
from src.access_policy_schema import reader_masked_columns
from src.db import get_analytics_db_readonly
from src.rbac import can_access_table
from src.repositories import sync_state_repo, table_registry_repo, users_repo
from src.session_telemetry import cowork
from src.sql_ident import quote_ident
from src.sync_state_key import fetch_sync_state_row_for_registry_row

logger = logging.getLogger(__name__)

SOURCE_TYPE = "claude_enterprise"
USAGE_SOURCE_TABLE, ENGAGEMENT_SOURCE_TABLE = SOURCE_TABLES
OTEL_PRODUCT = "claude_code"
COWORK_PRODUCT = "cowork"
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
    "claude_code_lines_added",
    "claude_code_lines_removed",
)
SCOPE_COLUMNS = ("date", "user_id", "email")
USAGE_COLUMNS = (*SCOPE_COLUMNS, "actor_type", "product", "total_tokens", "requests")
LINE_METRICS = ("claude_code_lines_added", "claude_code_lines_removed")
ENGAGEMENT_COLUMNS = (*SCOPE_COLUMNS, *(metric for metric in ENGAGEMENT_METRICS if metric not in LINE_METRICS))
NUMERIC_TYPE = re.compile(r"U?(TINY|SMALL|BIG|HUGE)INT|U?INTEGER|FLOAT|DOUBLE|DECIMAL")


LEADERS_TOP_N = 10
LEADERS_MAX_ROWS = 50
MAX_EMAILS_PER_SEAT = 2
LEADERBOARD_COLUMNS = frozenset({"date", "email", "actor_type", "product", "total_tokens", "requests"})
SEAT_TOKEN_COLUMNS = frozenset({"date", "email", "actor_type", "product", "total_tokens"})
NO_AGNES_ACCOUNT = "Seat user without an Agnes account"
OUTSIDE_CLAUDE_CODE = f"product IS DISTINCT FROM '{OTEL_PRODUCT}'"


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


def read_seat_tokens_by_email(user: dict, period_days: int, conn: duckdb.DuckDBPyConnection) -> dict[str, dict] | None:
    usage_row = _granted(table_registry_repo().list_by_source(SOURCE_TYPE), USAGE_SOURCE_TABLE, user, conn)
    if usage_row is None:
        return None
    params = {"since": period_start(period_days).date(), "me": str(user.get("email") or "").lower()}
    analytics = get_analytics_db_readonly()
    try:
        governed = _governed_source(analytics, usage_row, user, tuple(sorted(SEAT_TOKEN_COLUMNS)))
        if governed is None:
            return None
        source, bound, masked, numbers = governed
        if masked & SEAT_TOKEN_COLUMNS or "total_tokens" not in numbers:
            return None
        telemetry_products = (OTEL_PRODUCT, COWORK_PRODUCT) if cowork.enabled() else (OTEL_PRODUCT,)
        outside = f"coalesce(product, '') NOT IN ({', '.join(repr(product) for product in telemetry_products)})"
        measured = analytics.execute(
            f"SELECT lower(email), coalesce(sum(total_tokens) FILTER (WHERE {outside}), 0), "
            f'count(DISTINCT "date") FILTER (WHERE {outside}), '
            "sum(total_tokens) IS NOT NULL "
            f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since AND email IS NOT NULL GROUP BY 1',
            {**bound, "since": params["since"]},
        ).fetchall()
    finally:
        analytics.close()
    if not measured or all(email == params["me"] for email, *_ in measured) or not any(row[3] for row in measured):
        return None
    return {email: {"tokens": int(tokens), "days": int(days)} for email, tokens, days, _ in measured}


def _granted(rows: list[dict], source_table: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict | None:
    return next(
        (row for row in rows if row.get("source_table") == source_table and can_access_table(user, row["id"], conn)),
        None,
    )


def _view_exists(analytics: duckdb.DuckDBPyConnection, name: str) -> bool:
    try:
        analytics.execute(f"SELECT 1 FROM {quote_ident(name)} LIMIT 0").fetchall()
    except duckdb.CatalogException as exc:
        if f"with name {name} does not exist" not in str(exc):
            raise
        return False
    return True


def _governed_source(
    analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, columns: tuple[str, ...]
) -> tuple[str, dict, frozenset[str], frozenset[str]] | None:
    relation = policied_relation(row["id"], user)
    if not _view_exists(analytics, relation.view_name):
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
    masked = (
        reader_masked_columns(row.get("access_policy_sql") or "", relation.params) if relation.policied else frozenset()
    )
    numbers = frozenset(column[0] for column in described if NUMERIC_TYPE.match(str(column[1])))
    return source, relation.params, masked, numbers


def _synced_at(row: dict) -> str | None:
    state = fetch_sync_state_row_for_registry_row(row, sync_state_repo().get_table_state)
    moment = state.get("last_sync") if state else None
    if moment is None:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _scope(
    analytics: duckdb.DuckDBPyConnection,
    row: dict,
    source: str,
    bound: dict,
    params: dict,
    where: str,
    sums: tuple[str, ...] = (),
) -> tuple[dict, list]:
    selects = (
        'min("date")',
        'max("date")',
        'count(DISTINCT user_id) FILTER (WHERE "date" >= $since)',
        'count(DISTINCT user_id) FILTER (WHERE "date" >= $since AND lower(email) IS DISTINCT FROM $me)',
        *(f'sum({quote_ident(column)}) FILTER (WHERE "date" >= $since)' for column in sums),
    )
    first_day, last_day, people, others, *totals = analytics.execute(
        f"SELECT {', '.join(selects)} FROM {source} WHERE {where}", {**bound, **params}
    ).fetchall()[0]
    scope = {
        "people": people,
        "only_you": others == 0,
        "first_day": first_day.isoformat() if first_day else None,
        "last_day": last_day.isoformat() if last_day else None,
        "synced_at": _synced_at(row),
    }
    return scope, totals


def _usage(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict | None:
    governed = _governed_source(analytics, row, user, USAGE_COLUMNS)
    if governed is None:
        return None
    source, bound, masked, numbers = governed
    tokens_sum, requests_sum = (
        f"sum({quote_ident(column)})" if column in numbers else "NULL" for column in ("total_tokens", "requests")
    )
    products = analytics.execute(
        f"SELECT product, {tokens_sum}, {requests_sum} "
        f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since GROUP BY product ORDER BY 2 DESC NULLS LAST, product',
        {**bound, "since": params["since"]},
    ).fetchall()
    scope, _ = _scope(analytics, row, source, bound, params, SEAT_USERS)
    outside = [tokens for product, tokens, _ in products if product != OTEL_PRODUCT]
    return {
        **scope,
        "tokens_outside_claude_code": None if None in outside else sum(outside),
        "products": [
            {"product": product, "tokens": tokens, "requests": requests, "counted_by_otel": product == OTEL_PRODUCT}
            for product, tokens, requests in products
        ],
        "leaderboard": _leaderboard(analytics, source, bound, params, masked, numbers),
    }


def _leaderboard(
    analytics: duckdb.DuckDBPyConnection,
    source: str,
    bound: dict,
    params: dict,
    masked: frozenset[str],
    numbers: frozenset[str],
) -> dict | None:
    from app.services.activity_summary import (
        leaderboard_teams,
        pooled_small_teams,
        ranked,
        team_display,
        team_names_by_user,
    )
    from app.switches import switch_value

    if not switch_value("activity_leaderboard"):
        return None
    if masked & LEADERBOARD_COLUMNS or not {"total_tokens", "requests"} <= numbers:
        return None
    window = {**bound, "since": params["since"]}
    seat = (
        "lower(email)"
        if _seat_ids_unreliable(analytics, source, window, masked)
        else "coalesce(CAST(user_id AS VARCHAR), lower(email))"
    )
    measured = analytics.execute(
        f'SELECT {seat}, arg_max(lower(email), "date"), bool_or(lower(email) = $me), '
        f"coalesce(sum(total_tokens) FILTER (WHERE {OUTSIDE_CLAUDE_CODE}), 0), "
        f"coalesce(sum(requests) FILTER (WHERE {OUTSIDE_CLAUDE_CODE}), 0), "
        f"coalesce(sum(total_tokens) FILTER (WHERE NOT ({OUTSIDE_CLAUDE_CODE})), 0), "
        f'count(DISTINCT "date") FILTER (WHERE {OUTSIDE_CLAUDE_CODE}), sum(total_tokens), sum(requests), '
        "count(product) "
        f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since AND email IS NOT NULL GROUP BY 1',
        {**window, "me": params["me"]},
    ).fetchall()
    if measured and (
        all(row[7] is None for row in measured)
        or all(row[8] is None for row in measured)
        or not any(row[9] for row in measured)
    ):
        return None
    if measured and all(row[2] for row in measured):
        return None
    try:
        all_users = users_repo().list_all()
        teams, no_team = leaderboard_teams(all_users)
    except Exception:
        logger.warning("could not read the teams for the claude enterprise leaderboard", exc_info=True)
        return None
    user_by_email = {str(u.get("email") or "").lower(): u for u in all_users if u.get("email")}
    teams_for_user = team_names_by_user(teams)
    rows = [
        {
            "email": email,
            "is_me": bool(mine),
            "user": user_by_email.get(email),
            "tokens": int(tokens),
            "requests": int(requests),
            "claude_code_tokens": int(claude_code or 0),
            "active_days": int(days),
        }
        for _, email, mine, tokens, requests, claude_code, days, *_ in measured
        if tokens or requests
    ]
    if not rows:
        return None
    ordered = ranked(rows, key=lambda row: (row["tokens"], row["requests"], row["active_days"]))
    top = [row for row in ordered if row["rank"] <= LEADERS_TOP_N][:LEADERS_MAX_ROWS]
    shown = {id(row) for row in top}
    mine_row = next((row for row in ordered if row["is_me"] and id(row) not in shown), None)

    def payload(row: dict) -> dict:
        person = row["user"]
        names = teams_for_user.get(person["id"], []) if person else []
        return {
            "rank": row["rank"],
            "display_name": _person_name(person, row["email"]),
            "team_label": ", ".join(team_display(name)[0] for name in names) or no_team,
            "tokens": row["tokens"],
            "requests": row["requests"],
            "claude_code_tokens": row["claude_code_tokens"],
            "active_days": row["active_days"],
            "is_me": row["is_me"],
        }

    by_user_id = {row["user"]["id"]: row for row in rows if row["user"]}
    seat_teams = []
    for name, member_ids in pooled_small_teams(teams):
        members = [by_user_id[uid] for uid in member_ids if uid in by_user_id]
        if not members:
            continue
        display_name, initials = team_display(name)
        seat_teams.append(
            {
                "name": name,
                "display_name": display_name,
                "initials": initials,
                "seat_users": len(members),
                "tokens": sum(row["tokens"] for row in members),
                "requests": sum(row["requests"] for row in members),
            }
        )
    seat_teams.sort(key=lambda team: (-team["tokens"], team["display_name"]))
    return {
        "rows": [payload(row) for row in top] + ([payload(mine_row)] if mine_row else []),
        "top_count": len(top),
        "teams": seat_teams,
    }


def _seat_ids_unreliable(
    analytics: duckdb.DuckDBPyConnection, source: str, window: dict, masked: frozenset[str]
) -> bool:
    if "user_id" in masked:
        return True
    emails_per_seat = analytics.execute(
        "SELECT max(emails) FROM (SELECT count(DISTINCT lower(email)) AS emails "
        f'FROM {source} WHERE {SEAT_USERS} AND "date" >= $since AND email IS NOT NULL GROUP BY user_id)',
        window,
    ).fetchone()[0]
    return (emails_per_seat or 0) > MAX_EMAILS_PER_SEAT


def _person_name(person: dict | None, email: str) -> str:
    if person is None:
        return NO_AGNES_ACCOUNT
    name = str(person.get("name") or "").strip()
    return name or email.split("@")[0]


def _engagement(analytics: duckdb.DuckDBPyConnection, row: dict, user: dict, params: dict) -> dict | None:
    governed = _governed_source(analytics, row, user, ENGAGEMENT_COLUMNS)
    if governed is None:
        return None
    source, bound, masked, numbers = governed
    summed = tuple(metric for metric in ENGAGEMENT_METRICS if metric in numbers)
    scope, totals = _scope(analytics, row, source, bound, params, "TRUE", summed)
    found = dict(zip(summed, totals, strict=True))
    measured = [(metric, found.get(metric)) for metric in ENGAGEMENT_METRICS]
    hidden = set(masked) | (set(ENGAGEMENT_METRICS) - numbers)
    if all(value is None for value in totals):
        hidden.update(ENGAGEMENT_METRICS)
    counts = [
        {"metric": metric, "value": value}
        for metric, value in measured
        if value or (value is None and scope["people"] and metric in hidden)
    ]
    return {**scope, "counts": counts}
