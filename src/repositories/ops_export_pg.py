from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.engine import Engine

from src.sql_ident import quote_ident

_STATE_ID = "default"

_VIEW_RE = re.compile(r"^ops_[a-z0-9_]{1,56}$")

_ACTOR_CLASS = (
    "CASE WHEN u.id IS NULL OR u.kind <> 'human' THEN 'service' "
    "WHEN cardinality(:domains) = 0 THEN 'human_unclassified' "
    "WHEN lower(split_part(u.email, '@', 2)) = ANY(:domains) THEN 'own' ELSE 'outside' END"
)

_CHANGES = (
    "FROM audit_log a "
    "JOIN unnest(:actions, :kinds) AS m(action, change_kind) ON m.action = a.action "
    "LEFT JOIN users u ON u.id = a.user_id "
    "WHERE a.timestamp >= :since AND a.action = ANY(:actions) AND a.result = 'success'"
)

_CHANGES_DAILY = (
    "SELECT CAST((a.timestamp AT TIME ZONE 'UTC') AS date) AS day, m.change_kind, "
    f"{_ACTOR_CLASS} AS actor_class, count(*) AS n, count(DISTINCT a.user_id) AS distinct_actors "
    f"{_CHANGES} GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
)

_CHANGES_RECENT = (
    "SELECT a.id, a.timestamp AS created_at, m.change_kind, a.action, "
    f"{_ACTOR_CLASS} AS actor_class, "
    "CASE WHEN a.action = 'memory.proposal_decide' "
    "AND a.resource ~ '^improvement_proposal:[A-Za-z0-9_-]{1,64}$' "
    "THEN split_part(a.resource, ':', 2) END AS target_id "
    f"{_CHANGES} ORDER BY a.timestamp DESC, a.id LIMIT :limit"
)

_STATE_COLUMNS = (
    "provisioned_at",
    "provisioned_slug",
    "last_attempt_at",
    "last_success_at",
    "last_error_class",
    "consecutive_failures",
    "paused",
    "tables",
)

_WRITABLE_STATE = tuple(c for c in _STATE_COLUMNS if c != "tables")


class OpsExportPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def state(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {', '.join(_STATE_COLUMNS)} FROM ops_export_state WHERE id = :id"),
                    {"id": _STATE_ID},
                )
                .mappings()
                .first()
            )
        if row is None:
            return {
                "provisioned_at": None,
                "provisioned_slug": None,
                "last_attempt_at": None,
                "last_success_at": None,
                "last_error_class": None,
                "consecutive_failures": 0,
                "paused": False,
                "tables": {},
            }
        out = dict(row)
        if isinstance(out["tables"], str):
            out["tables"] = json.loads(out["tables"])
        return out

    def set_state(self, **values: Any) -> None:
        unknown = sorted(set(values) - set(_WRITABLE_STATE))
        if unknown:
            raise ValueError(f"unknown ops export state column(s): {', '.join(unknown)}")
        if not values:
            return
        cols = ", ".join(["id", *values])
        binds = ", ".join([":id", *(f":{c}" for c in values)])
        sets = [
            "provisioned_at = COALESCE(ops_export_state.provisioned_at, EXCLUDED.provisioned_at)"
            if c == "provisioned_at"
            else f"{c} = EXCLUDED.{c}"
            for c in values
        ]
        sets.append("updated_at = current_timestamp")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO ops_export_state ({cols}) VALUES ({binds}) "
                    f"ON CONFLICT (id) DO UPDATE SET {', '.join(sets)}"
                ),
                {"id": _STATE_ID, **values},
            )

    def is_provisioned(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT provisioned_at IS NOT NULL FROM ops_export_state WHERE id = :id"),
                    {"id": _STATE_ID},
                ).scalar()
            )

    def claim_run(self, holder: str, *, now: datetime, ttl_s: int) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO ops_export_state (id) VALUES (:id) ON CONFLICT (id) DO NOTHING"),
                {"id": _STATE_ID},
            )
            claimed = conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET run_claim_holder = :holder, run_claim_until = :until "
                    "WHERE id = :id AND (run_claim_until IS NULL OR run_claim_until < :now OR run_claim_holder = :holder) "
                    "RETURNING id"
                ),
                {"id": _STATE_ID, "holder": holder, "now": now, "until": now + timedelta(seconds=int(ttl_s))},
            ).first()
        return claimed is not None

    def release_run(self, holder: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET run_claim_holder = NULL, run_claim_until = NULL "
                    "WHERE id = :id AND run_claim_holder = :holder"
                ),
                {"id": _STATE_ID, "holder": holder},
            )

    def reset_run_state(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET tables = '{}'::jsonb, last_success_at = NULL, last_attempt_at = NULL, "
                    "last_error_class = NULL, consecutive_failures = 0, paused = false, "
                    "updated_at = current_timestamp WHERE id = :id"
                ),
                {"id": _STATE_ID},
            )

    def record_table(self, table: str, outcome: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO ops_export_state (id, tables) VALUES (:id, jsonb_build_object(CAST(:table AS text), CAST(:outcome AS jsonb))) "
                    "ON CONFLICT (id) DO UPDATE SET "
                    "tables = ops_export_state.tables || jsonb_build_object(CAST(:table AS text), CAST(:outcome AS jsonb)), "
                    "updated_at = current_timestamp"
                ),
                {"id": _STATE_ID, "table": table, "outcome": json.dumps(outcome)},
            )

    def ops_view_columns(self) -> dict[str, list[dict[str, str]]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c "
                    "JOIN pg_views v ON v.viewname::text = c.table_name::text AND v.schemaname::text = c.table_schema::text "
                    "WHERE c.table_schema = current_schema() AND c.table_name LIKE 'ops\\_%' ESCAPE '\\' "
                    "ORDER BY c.table_name, c.ordinal_position"
                )
            ).all()
        views: dict[str, list[dict[str, str]]] = {}
        for view, column, data_type in rows:
            if _VIEW_RE.fullmatch(view):
                views.setdefault(view, []).append({"name": column, "type": data_type})
        return views

    def read_view(
        self,
        view: str,
        columns: list[dict[str, str]],
        *,
        since_day: date | None = None,
        since_column: str = "day",
    ) -> list[dict[str, Any]]:
        if not _VIEW_RE.fullmatch(view):
            raise ValueError("not an ops view")
        statement = f"SELECT * FROM {quote_ident(view)}"
        params: dict[str, Any] = {}
        if since_day is not None and any(c["name"] == since_column for c in columns):
            statement += f" WHERE {quote_ident(since_column)} >= :since_day"
            params["since_day"] = (
                since_day if since_column == "day" else datetime.combine(since_day, time.min, tzinfo=UTC)
            )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(statement), params).mappings().all()]

    def _read_changes(
        self,
        statement: str,
        *,
        since: datetime,
        kinds: Mapping[str, str],
        own_domains: Sequence[str],
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        query = sa.text(statement).bindparams(
            sa.bindparam("actions", type_=ARRAY(sa.String)),
            sa.bindparam("kinds", type_=ARRAY(sa.String)),
            sa.bindparam("domains", type_=ARRAY(sa.String)),
        )
        params: dict[str, Any] = {
            "actions": list(kinds),
            "kinds": list(kinds.values()),
            "domains": list(own_domains),
            "since": since,
        }
        if limit is not None:
            params["limit"] = limit
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).mappings().all()]

    def change_events_daily(
        self, *, since: datetime, kinds: Mapping[str, str], own_domains: Sequence[str]
    ) -> list[dict[str, Any]]:
        return self._read_changes(_CHANGES_DAILY, since=since, kinds=kinds, own_domains=own_domains)

    def change_events_recent(
        self, *, since: datetime, kinds: Mapping[str, str], own_domains: Sequence[str], limit: int
    ) -> list[dict[str, Any]]:
        return self._read_changes(_CHANGES_RECENT, since=since, kinds=kinds, own_domains=own_domains, limit=limit)
