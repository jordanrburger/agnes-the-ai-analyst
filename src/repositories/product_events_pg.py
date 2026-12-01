from __future__ import annotations

import json
from collections.abc import Collection, Iterator
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_REQUIRED = ("event_id", "occurred_at", "instance", "actor_kind", "section", "event", "client_kind")

_OPTIONAL = (
    "crm_account_id",
    "person_id",
    "email_domain",
    "client_name",
    "object_id",
    "agent_slug",
    "tool_name",
    "duration_ms",
    "ok",
    "error_type",
    "trigger",
)

_WRITABLE = (*_REQUIRED, *_OPTIONAL, "attrs", "schema_version")

_UPDATABLE = tuple(c for c in _WRITABLE if c != "event_id")

_EXPORT_COLUMNS = ("recorded_at", *_WRITABLE)

_STATE_ID = "default"

_STATE_COLUMNS = (
    "last_success_at",
    "last_error",
    "paused",
    "consecutive_exhausted_batches",
    "rejected_records",
    "live_since",
    "last_flush_at",
)

_OUTCOME_COLUMNS = ("last_success_at", "last_error", "paused", "consecutive_exhausted_batches")


def _decode(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    if isinstance(row.get("attrs"), str):
        row["attrs"] = json.loads(row["attrs"])
    return row


def _append_statement(upsert: bool) -> sa.TextClause:
    columns = ", ".join(_WRITABLE)
    binds = ", ".join("CAST(:attrs AS jsonb)" if c == "attrs" else f":{c}" for c in _WRITABLE)
    head = f"INSERT INTO product_events ({columns}) VALUES ({binds}) ON CONFLICT (event_id) "
    if not upsert:
        return sa.text(head + "DO NOTHING RETURNING event_id")
    sets = ", ".join(
        [
            *(f"{c} = EXCLUDED.{c}" for c in _UPDATABLE),
            "recorded_at = current_timestamp",
            "sent_at = NULL",
            "attempts = 0",
            "next_attempt_at = NULL",
            "last_error = NULL",
        ]
    )
    current = ", ".join(f"product_events.{c}" for c in _UPDATABLE)
    incoming = ", ".join(f"EXCLUDED.{c}" for c in _UPDATABLE)
    return sa.text(head + f"DO UPDATE SET {sets} WHERE ({current}) IS DISTINCT FROM ({incoming}) RETURNING event_id")


_APPEND = _append_statement(False)
_UPSERT = _append_statement(True)


class ProductEventsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def append(self, row: dict[str, Any], *, conn: Connection | None = None, upsert: bool = False) -> str | None:
        missing = [c for c in _REQUIRED if row.get(c) is None]
        if missing:
            raise ValueError(f"product event row is missing {missing}")
        params = {c: row.get(c) for c in _WRITABLE}
        params["attrs"] = json.dumps(row.get("attrs") or {})
        params["schema_version"] = int(row.get("schema_version") or 1)
        statement = _UPSERT if upsert else _APPEND
        if conn is not None:
            return conn.execute(statement, params).scalar()
        with self._engine.begin() as own:
            return own.execute(statement, params).scalar()

    def claim(self, *, limit: int, now: datetime, lease_s: int) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE product_events SET next_attempt_at = :lease "
                        "WHERE event_id IN (SELECT event_id FROM product_events "
                        "WHERE sent_at IS NULL AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
                        "ORDER BY occurred_at, event_id LIMIT :limit FOR UPDATE SKIP LOCKED) "
                        "RETURNING *"
                    ),
                    {"now": now, "lease": now + timedelta(seconds=int(lease_s)), "limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return sorted((_decode(r) for r in rows), key=lambda r: (r["occurred_at"], r["event_id"]))

    def has_due(self, *, now: datetime) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM product_events "
                    "WHERE sent_at IS NULL AND (next_attempt_at IS NULL OR next_attempt_at <= :now) LIMIT 1"
                ),
                {"now": now},
            ).first()
        return row is not None

    def mark_sent(self, ids: Collection[str], *, lease: datetime | None = None) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE product_events SET sent_at = current_timestamp WHERE event_id = ANY(:ids) "
                    "AND (CAST(:lease AS timestamptz) IS NULL OR next_attempt_at = :lease)"
                ),
                {"ids": ids, "lease": lease},
            )

    def defer(self, ids: Collection[str], *, error: str, next_at: datetime, lease: datetime | None = None) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE product_events "
                    "SET attempts = attempts + 1, last_error = :err, next_attempt_at = :next "
                    "WHERE event_id = ANY(:ids) "
                    "AND (CAST(:lease AS timestamptz) IS NULL OR next_attempt_at = :lease)"
                ),
                {"err": error, "next": next_at, "ids": ids, "lease": lease},
            )

    def drop(self, ids: Collection[str], *, error: str, lease: datetime | None = None) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE product_events "
                    "SET sent_at = current_timestamp, attempts = attempts + 1, last_error = :err "
                    "WHERE event_id = ANY(:ids) "
                    "AND (CAST(:lease AS timestamptz) IS NULL OR next_attempt_at = :lease)"
                ),
                {"err": error, "ids": ids, "lease": lease},
            )

    def prune(self, *, before: datetime) -> dict[str, int]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "WITH deleted AS (DELETE FROM product_events WHERE occurred_at < :before "
                        "RETURNING sent_at IS NOT NULL AS was_sent) "
                        "SELECT count(*) FILTER (WHERE was_sent) AS sent, "
                        "count(*) FILTER (WHERE NOT was_sent) AS unsent FROM deleted"
                    ),
                    {"before": before},
                )
                .mappings()
                .one()
            )
        return {"sent": int(row["sent"] or 0), "unsent": int(row["unsent"] or 0)}

    def backlog(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) AS count, MIN(recorded_at) AS oldest FROM product_events WHERE sent_at IS NULL"
                    )
                )
                .mappings()
                .one()
            )
        return {"count": int(row["count"] or 0), "oldest_pending_at": row["oldest"]}

    def state(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {', '.join(_STATE_COLUMNS)} FROM product_events_state WHERE id = :id"),
                    {"id": _STATE_ID},
                )
                .mappings()
                .first()
            )
        if row is None:
            return {
                "last_success_at": None,
                "last_error": None,
                "paused": False,
                "consecutive_exhausted_batches": 0,
                "rejected_records": 0,
                "live_since": None,
                "last_flush_at": None,
            }
        return dict(row)

    def set_state(
        self,
        *,
        last_success_at: datetime | None = None,
        last_error: str | None = None,
        paused: bool | None = None,
        consecutive_exhausted_batches: int | None = None,
        clear_error: bool = False,
        live_since: datetime | None = None,
        last_flush_at: datetime | None = None,
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if last_success_at is not None:
            values["last_success_at"] = last_success_at
        if clear_error:
            values["last_error"] = None
        elif last_error is not None:
            values["last_error"] = last_error
        if paused is not None:
            values["paused"] = paused
        if consecutive_exhausted_batches is not None:
            values["consecutive_exhausted_batches"] = consecutive_exhausted_batches
        if live_since is not None:
            values["live_since"] = live_since
        if last_flush_at is not None:
            values["last_flush_at"] = last_flush_at
        if not values:
            return self.state()
        cols = ", ".join(["id", *values])
        binds = ", ".join([":id", *(f":{c}" for c in values)])
        sets = [
            "live_since = COALESCE(product_events_state.live_since, EXCLUDED.live_since)"
            if c == "live_since"
            else f"{c} = EXCLUDED.{c}"
            for c in values
        ]
        if any(c in values for c in _OUTCOME_COLUMNS):
            sets.append("updated_at = GREATEST(product_events_state.updated_at, current_timestamp)")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO product_events_state ({cols}) VALUES ({binds}) "
                    f"ON CONFLICT (id) DO UPDATE SET {', '.join(sets)}"
                ),
                {"id": _STATE_ID, **values},
            )
        return self.state()

    def record_rejected(self, *, count: int, error: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO product_events_state (id, last_error, rejected_records) "
                    "VALUES (:id, :error, :count) "
                    "ON CONFLICT (id) DO UPDATE SET "
                    "last_error = EXCLUDED.last_error, "
                    "rejected_records = product_events_state.rejected_records + EXCLUDED.rejected_records, "
                    "updated_at = GREATEST(product_events_state.updated_at, current_timestamp)"
                ),
                {"id": _STATE_ID, "error": error, "count": int(count)},
            )
        return self.state()

    def record_failure(self, *, error: str, pause_after: int) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO product_events_state (id, last_error, consecutive_exhausted_batches, paused) "
                        "VALUES (:id, :error, 1, :pause_now) "
                        "ON CONFLICT (id) DO UPDATE SET "
                        "last_error = EXCLUDED.last_error, "
                        "consecutive_exhausted_batches = product_events_state.consecutive_exhausted_batches + 1, "
                        "paused = product_events_state.paused "
                        "OR product_events_state.consecutive_exhausted_batches + 1 >= :pause_after, "
                        "updated_at = GREATEST(product_events_state.updated_at, current_timestamp) "
                        "RETURNING consecutive_exhausted_batches, paused"
                    ),
                    {"id": _STATE_ID, "error": error, "pause_now": pause_after <= 1, "pause_after": pause_after},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def claim_probe(self, *, now: datetime, interval_s: int) -> bool:
        with self._engine.begin() as conn:
            claimed = conn.execute(
                sa.text(
                    "UPDATE product_events_state SET updated_at = :now WHERE id = :id AND paused AND updated_at <= :due"
                ),
                {"id": _STATE_ID, "now": now, "due": now - timedelta(seconds=interval_s)},
            ).rowcount
        return bool(claimed)

    def counts_since(self, since: datetime) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT event, count(*) AS n FROM product_events WHERE recorded_at >= :since GROUP BY event"),
                {"since": since},
            ).all()
        return {r[0]: int(r[1]) for r in rows}

    def home_usage(self, since: datetime, max_persons: int, only: list[str] | None = None) -> dict[str, Any]:
        totals = sa.text(
            "WITH ev AS ("
            " SELECT event, person_id, attrs FROM product_events"
            " WHERE occurred_at >= :since AND actor_kind = 'person'"
            " AND event IN ('home.viewed', 'home.item_opened', 'home.pin_changed')),"
            " viewers AS (SELECT DISTINCT person_id FROM ev WHERE event = 'home.viewed' AND person_id IS NOT NULL)"
            " SELECT"
            " count(DISTINCT ev.person_id) FILTER (WHERE event = 'home.viewed') AS people,"
            " count(*) FILTER (WHERE event = 'home.viewed') AS visits,"
            " count(DISTINCT ev.person_id) FILTER (WHERE event = 'home.item_opened' AND attrs->>'item' IN ('number', 'needs_you') AND viewers.person_id IS NOT NULL) AS acted_people,"
            " count(*) FILTER (WHERE event = 'home.item_opened' AND attrs->>'item' IN ('number', 'needs_you')) AS opens,"
            " count(*) FILTER (WHERE event = 'home.pin_changed' AND attrs->>'change' = 'added') AS pins_added,"
            " count(*) FILTER (WHERE event = 'home.pin_changed' AND attrs->>'change' = 'removed') AS pins_removed"
            " FROM ev LEFT JOIN viewers ON viewers.person_id = ev.person_id"
        )
        kinds = sa.text(
            "SELECT attrs->>'item' AS item, attrs->>'kind' AS kind,"
            " count(*) AS opens, count(DISTINCT person_id) AS people"
            " FROM product_events"
            " WHERE occurred_at >= :since AND actor_kind = 'person' AND event = 'home.item_opened'"
            " GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2"
        )
        people = sa.text(
            "SELECT person_id,"
            " count(DISTINCT (occurred_at AT TIME ZONE 'UTC')::date) FILTER (WHERE event = 'home.viewed') AS days,"
            " count(*) FILTER (WHERE event = 'home.viewed') AS visits,"
            " count(*) FILTER (WHERE event = 'home.item_opened' AND attrs->>'item' IN ('number', 'needs_you')) AS opens,"
            " max(occurred_at) AS last_at"
            " FROM product_events"
            " WHERE occurred_at >= :since AND actor_kind = 'person' AND person_id IS NOT NULL"
            " AND event IN ('home.viewed', 'home.item_opened')"
            + (" AND person_id = ANY(:only)" if only is not None else "")
            + " GROUP BY person_id ORDER BY days DESC, opens DESC, last_at DESC"
            " LIMIT :cap"
        )
        with self._engine.connect() as conn:
            row = conn.execute(totals, {"since": since}).mappings().one()
            rows = conn.execute(kinds, {"since": since}).mappings().all()
            persons = (
                conn.execute(people, {"since": since, "cap": max_persons + 1, "only": only or []}).mappings().all()
            )
        return {
            **{k: int(v or 0) for k, v in row.items()},
            "persons": [
                {
                    "person_id": r["person_id"],
                    "days": int(r["days"]),
                    "visits": int(r["visits"]),
                    "opens": int(r["opens"]),
                    "last_at": r["last_at"],
                }
                for r in persons
            ],
            "kinds": [
                {"item": r["item"], "kind": r["kind"], "opens": int(r["opens"]), "people": int(r["people"])}
                for r in rows
                if r["item"] in ("number", "needs_you")
            ],
        }

    def export_rows(self, *, since: datetime, until: datetime) -> Iterator[dict[str, Any]]:
        statement = sa.text(
            f"SELECT {', '.join(_EXPORT_COLUMNS)} FROM product_events "
            "WHERE occurred_at >= :since AND occurred_at < :until ORDER BY occurred_at, event_id"
        )
        with self._engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(statement, {"since": since, "until": until})
            for row in result.mappings().yield_per(500):
                yield _decode(row)

    def upsert_client_name(
        self,
        *,
        credential_key: str,
        client_name: str | None,
        client_version: str | None,
        user_agent: str | None,
        now: datetime,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO mcp_client_names "
                    "(credential_key, client_name, client_version, user_agent, first_seen_at, last_seen_at) "
                    "VALUES (:key, :name, :version, :ua, :now, :now) "
                    "ON CONFLICT (credential_key) DO UPDATE SET "
                    "client_name = EXCLUDED.client_name, client_version = EXCLUDED.client_version, "
                    "user_agent = EXCLUDED.user_agent, last_seen_at = EXCLUDED.last_seen_at"
                ),
                {"key": credential_key, "name": client_name, "version": client_version, "ua": user_agent, "now": now},
            )

    def client_name_for(self, credential_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT client_name, client_version, user_agent FROM mcp_client_names "
                        "WHERE credential_key = :key"
                    ),
                    {"key": credential_key},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def prune_client_names(self, *, before: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM mcp_client_names WHERE last_seen_at < :before"), {"before": before}
            )
        return int(result.rowcount or 0)
