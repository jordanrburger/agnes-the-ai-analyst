from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from app.chat.data_overview import (
    MAX_DETAILED_TABLES,
    MAX_METRICS,
    OverviewColumn,
    OverviewInputs,
    OverviewMetric,
    OverviewModel,
    OverviewTable,
)
from connectors.internal.claude_enterprise_notes import (
    schema_with_claude_enterprise_notes,
    with_claude_enterprise_notes,
)

logger = logging.getLogger(__name__)

USAGE_WINDOW_DAYS = 90
MIN_OWN_RANKED = 3

_LOCAL_SCHEMA_MODES = frozenset({"local", "materialized"})


def _accessible_table_ids(user: dict, conn: Any) -> list[str] | None:
    from src.rbac import get_accessible_tables

    return get_accessible_tables(user, conn)


def _registry_rows() -> list[dict]:
    from src.repositories import table_registry_repo

    return table_registry_repo().list_all()


def _ranking(*, since: datetime, until: datetime, user_id: str | None = None) -> list[dict]:
    from src.repositories import usage_repo

    return usage_repo().table_usage_ranking(since=since, until=until, user_id=user_id)


def _columns_for(conn: Any, user: dict, table_id: str) -> list[dict]:
    from app.api.v2_schema import build_schema
    from connectors.bigquery.access import get_bq_access

    return schema_with_claude_enterprise_notes(build_schema(conn, user, table_id, bq=get_bq_access()), user, conn)[
        "columns"
    ]


def _schema_withheld(row: dict) -> bool:
    from src.source_access.modes import ModeResolver, is_bigquery_row
    from src.source_access.refusals import EnforcementUnresolvable
    from src.source_access.stored_results import materialized_withheld

    if not is_bigquery_row(row):
        return False
    try:
        resolver = ModeResolver()
        return resolver.is_protected(row) or materialized_withheld(row, resolver=resolver)
    except EnforcementUnresolvable:
        return True


def _metrics_for(user: dict, conn: Any) -> list[dict]:
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo

    allowed = get_accessible_tables(user, conn)
    allowed_set = None if allowed is None else set(allowed)
    return [r for r in metric_repo().list() if _first_inaccessible_table(r, allowed_set) is None]


def _models_for(user: dict, conn: Any) -> list[dict]:
    from src.claude_md import _semantic_layer_models

    return _semantic_layer_models(conn, user=user)


def _flavor(row: dict) -> str:
    from app.api.v2_catalog import _flavor_for

    return _flavor_for(row.get("source_type") or "", row.get("query_mode") or "")


def _usable(ranked: list[dict], reachable: dict[str, dict]) -> list[str]:
    out: list[str] = []
    for row in ranked:
        table_id = row.get("table_id") or ""
        if not row.get("registered") or table_id not in reachable or table_id in out:
            continue
        if int(row.get("queries") or 0) - int(row.get("failed") or 0) <= 0:
            continue
        out.append(table_id)
    return out


def _table(row: dict, *, columns: tuple[OverviewColumn, ...] | None) -> OverviewTable:
    return OverviewTable(
        id=str(row.get("id") or ""),
        query_mode=str(row.get("query_mode") or "local"),
        sql_flavor=_flavor(row),
        description=str(row.get("description") or ""),
        columns=columns,
    )


def _detailed(row: dict, user: dict, conn: Any) -> OverviewTable:
    mode = row.get("query_mode") or "local"
    if mode not in _LOCAL_SCHEMA_MODES and (row.get("source_type") or "") != "internal":
        return _table(row, columns=None)
    if _schema_withheld(row):
        return _table(row, columns=None)
    try:
        columns = tuple(
            OverviewColumn(
                name=str(c.get("name") or ""),
                type=str(c.get("type") or ""),
                description=str(c.get("description") or ""),
            )
            for c in _columns_for(conn, user, str(row.get("id")))
        )
    except Exception:
        logger.warning("data overview: schema unavailable for %s", row.get("id"), exc_info=True)
        return _table(row, columns=None)
    return _table(row, columns=columns)


def _metrics(user: dict, conn: Any) -> tuple[OverviewMetric, ...]:
    try:
        rows = _metrics_for(user, conn)
    except Exception:
        logger.warning("data overview: metrics unavailable", exc_info=True)
        return ()
    rows = sorted(rows, key=lambda r: (str(r.get("updated_at") or ""), str(r.get("name") or "")), reverse=True)
    out = []
    for r in rows[:MAX_METRICS]:
        category = str(r.get("category") or "")
        out.append(
            OverviewMetric(
                id=f"{category}/{r.get('name')}",
                category=category,
                description=str(r.get("description") or ""),
                sql=None
                if (r.get("sql_variants") or r.get("notes") or r.get("validation"))
                else (r.get("sql") or None),
            )
        )
    return tuple(out)


def _models(user: dict, conn: Any) -> tuple[OverviewModel, ...]:
    try:
        rows = _models_for(user, conn)
    except Exception:
        logger.warning("data overview: semantic models unavailable", exc_info=True)
        return ()
    return tuple(
        OverviewModel(slug=str(r.get("slug") or ""), description=str(r.get("description") or ""))
        for r in rows
        if r.get("slug")
    )


def gather_overview_inputs(user: dict, conn: Any, *, as_of: datetime) -> OverviewInputs | None:
    allowed = _accessible_table_ids(user, conn)
    allowed_set = None if allowed is None else set(allowed)
    reachable = (
        {}
        if allowed_set == set()
        else {
            str(r["id"]): r
            for r in with_claude_enterprise_notes(
                [r for r in _registry_rows() if r.get("id") and (allowed_set is None or r["id"] in allowed_set)]
            )
        }
    )
    models = _models(user, conn)
    metrics = _metrics(user, conn)
    if not reachable:
        if not models and not metrics:
            return None
        return OverviewInputs(
            user_email=str(user.get("email") or ""), as_of=as_of, ranking="none", metrics=metrics, models=models
        )

    since = as_of - timedelta(days=USAGE_WINDOW_DAYS)
    ranking = "user"
    try:
        ordered = _usable(_ranking(since=since, until=as_of, user_id=str(user.get("id") or "")), reachable)
        if len(ordered) < MIN_OWN_RANKED:
            fill = [t for t in _usable(_ranking(since=since, until=as_of), reachable) if t not in ordered]
            if fill or ordered:
                ranking = "instance" if fill else "user"
            ordered = [*ordered, *fill]
    except Exception:
        logger.warning("data overview: table ranking unavailable", exc_info=True)
        ordered = []
    if not ordered:
        ranking = "none"

    detailed_ids = ordered[:MAX_DETAILED_TABLES]
    detailed = tuple(_detailed(reachable[t], user, conn) for t in detailed_ids)
    rest = [t for t in ordered[MAX_DETAILED_TABLES:]]
    rest += sorted(t for t in reachable if t not in ordered)
    listed = tuple(_table(reachable[t], columns=None) for t in rest)

    return OverviewInputs(
        user_email=str(user.get("email") or ""),
        as_of=as_of,
        ranking=ranking,
        detailed=detailed,
        listed=listed,
        metrics=metrics,
        models=models,
    )
