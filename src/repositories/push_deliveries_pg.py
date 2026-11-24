from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.push.statuses import (
    BURST_WINDOW_S,
    CLAIM_STALE_S,
    CLAIMED,
    COALESCED,
    MISSING,
    NOT_CLAIMABLE,
    PRUNE_BATCH,
    QUEUED,
    SENDING,
    SENT,
    STALE,
    SUPERSEDED,
    SUPPRESSED_BURST,
    is_claimable,
)

_COLUMNS = (
    "id, event_key, kind, user_id, device_id, binding_generation, session_id, target_id, expires_at, "
    "status, attempts, apns_id, last_status, last_reason, created_at, updated_at, sent_at, claimed_at, "
    "arm_generation, claim_token, notification_id, generation"
)
_DEVICE_COLUMNS = "id, user_id, token_jti, topic, environment, device_token, binding_generation, disabled_at, capabilities, alert_level"


class PushDeliveriesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def enqueue(
        self,
        *,
        event_key: str,
        kind: str,
        user_id: str,
        device_id: str,
        binding_generation: int,
        session_id: str | None,
        target_id: str | None,
        expires_at: datetime | None,
        notification_id: str | None = None,
        generation: int | None = None,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            return self.enqueue_on(
                conn,
                event_key=event_key,
                kind=kind,
                user_id=user_id,
                device_id=device_id,
                binding_generation=binding_generation,
                session_id=session_id,
                target_id=target_id,
                expires_at=expires_at,
                notification_id=notification_id,
                generation=generation,
            )

    def enqueue_on(
        self,
        conn: sa.Connection,
        *,
        event_key: str,
        kind: str,
        user_id: str,
        device_id: str,
        binding_generation: int,
        session_id: str | None,
        target_id: str | None,
        expires_at: datetime | None,
        notification_id: str | None = None,
        generation: int | None = None,
        status: str = QUEUED,
    ) -> dict[str, Any] | None:
        row = conn.execute(
            sa.text(
                "INSERT INTO push_deliveries (id, event_key, kind, user_id, device_id, binding_generation, "
                "session_id, target_id, expires_at, status, attempts, created_at, updated_at, arm_generation, "
                "notification_id, generation) "
                "VALUES (:id, :ek, :kind, :u, :d, :g, :s, :t, :exp, :st, 0, :now, :now, 0, :nid, :gen) "
                "ON CONFLICT (event_key, device_id) DO UPDATE SET status = 'queued', attempts = 0, "
                "binding_generation = EXCLUDED.binding_generation, expires_at = EXCLUDED.expires_at, "
                "last_reason = NULL, claimed_at = NULL, updated_at = EXCLUDED.updated_at, "
                "arm_generation = push_deliveries.arm_generation + 1 "
                "WHERE push_deliveries.status = 'suppressed_present' "
                "OR (push_deliveries.kind = 'retract' AND push_deliveries.notification_id IS NOT NULL "
                "AND push_deliveries.status IN ('suppressed_resolved', 'expired', 'failed', 'unavailable')) "
                "RETURNING id, arm_generation"
            ),
            {
                "id": str(uuid.uuid4()),
                "ek": event_key,
                "kind": kind,
                "u": user_id,
                "d": device_id,
                "g": binding_generation,
                "s": session_id,
                "t": target_id,
                "exp": expires_at,
                "now": datetime.now(UTC),
                "nid": notification_id,
                "gen": generation,
                "st": status,
            },
        ).first()
        return None if row is None else {"id": str(row.id), "arm_generation": int(row.arm_generation)}

    def get(self, delivery_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id"), {"id": delivery_id}
            ).first()
        return None if row is None else dict(row._mapping)

    @contextmanager
    def send_scope(self, delivery_id: str, *, arm_generation: int, coalesce_seconds: int) -> Iterator[SendScope]:
        with self._engine.begin() as conn:
            yield _claim(conn, delivery_id, arm_generation, coalesce_seconds)

    def settle(
        self,
        delivery_id: str,
        status: str,
        *,
        arm_generation: int | None = None,
        claim_token: str | None = None,
        last_status: int | None = None,
        last_reason: str | None = None,
        apns_id: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            return _settle(
                conn,
                delivery_id,
                status,
                arm_generation=arm_generation,
                claim_token=claim_token,
                last_status=last_status,
                last_reason=last_reason,
                apns_id=apns_id,
            )

    def sent_cards(self, session_id: str, target_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id, device_id, binding_generation FROM push_deliveries "
                    "WHERE event_key = :ek AND session_id = :s AND kind IN ('approval', 'question') "
                    "AND status = :sent"
                ),
                {"ek": f"card:{target_id}", "s": session_id, "sent": SENT},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def recent_inbox_counts_on(self, conn: sa.Connection, device_ids: Sequence[str]) -> dict[str, int]:
        if not device_ids:
            return {}
        rows = conn.execute(
            sa.text(
                "SELECT device_id, count(*) AS n FROM push_deliveries "
                "WHERE device_id = ANY(CAST(:ids AS text[])) AND session_id IS NULL AND kind = 'inbox' "
                "AND status IN ('queued', 'retry', 'sending', 'sent') "
                "AND COALESCE(sent_at, created_at) > :since GROUP BY device_id"
            ),
            {"ids": list(device_ids), "since": datetime.now(UTC) - timedelta(seconds=BURST_WINDOW_S)},
        ).fetchall()
        return {str(r.device_id): int(r.n) for r in rows}

    def arm_summary(
        self, *, user_id: str, device_id: str, binding_generation: int, delay_s: int, ttl_s: int
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            return self.arm_summary_on(
                conn,
                user_id=user_id,
                device_id=device_id,
                binding_generation=binding_generation,
                delay_s=delay_s,
                ttl_s=ttl_s,
            )

    def arm_summary_on(
        self, conn: sa.Connection, *, user_id: str, device_id: str, binding_generation: int, delay_s: int, ttl_s: int
    ) -> dict[str, Any] | None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"push-summary:{device_id}"}
        )
        state = conn.execute(
            sa.text(
                "SELECT count(*) FILTER (WHERE status IN ('queued', 'retry', 'sending')) AS waiting, "
                "max(sent_at) AS last_sent FROM push_deliveries "
                "WHERE device_id = :d AND session_id IS NULL AND kind = 'inbox_summary' AND binding_generation = :g"
            ),
            {"d": device_id, "g": binding_generation},
        ).one()
        if state.waiting:
            return None
        now = datetime.now(UTC)
        run_after = now + timedelta(seconds=delay_s)
        if state.last_sent is not None:
            run_after = max(run_after, state.last_sent + timedelta(seconds=BURST_WINDOW_S))
        armed = self.enqueue_on(
            conn,
            event_key=f"inbox_summary:{device_id}:{uuid.uuid4()}",
            kind="inbox_summary",
            user_id=user_id,
            device_id=device_id,
            binding_generation=binding_generation,
            session_id=None,
            target_id=None,
            expires_at=now + timedelta(seconds=ttl_s),
        )
        return None if armed is None else {**armed, "run_after": run_after}

    def burst_waiting(self, device_id: str, *, since: datetime, needs_you_kinds: Sequence[str]) -> dict[str, int]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT count(*) FILTER (WHERE n.kind = ANY(CAST(:nyk AS text[]))) AS asks, "
                    "count(*) FILTER (WHERE NOT (n.kind = ANY(CAST(:nyk AS text[])))) AS updates "
                    "FROM push_deliveries d JOIN notifications n ON n.id = d.notification_id "
                    "AND n.user_id = d.user_id AND n.push_generation = d.generation "
                    "WHERE d.device_id = :d AND d.session_id IS NULL AND d.kind = 'inbox' AND d.status = :st "
                    "AND d.updated_at > :since AND n.read_at IS NULL AND n.resolved_at IS NULL"
                ),
                {"d": device_id, "st": SUPPRESSED_BURST, "since": since, "nyk": list(needs_you_kinds)},
            ).one()
        return {"asks": int(row.asks), "updates": int(row.updates)}

    def claim_closures_on(self, conn: sa.Connection, *, limit: int) -> list[int]:
        return [
            int(i)
            for i in conn.execute(
                sa.text(
                    "SELECT id FROM push_inbox_closures WHERE not_before <= now() "
                    "ORDER BY not_before, id LIMIT :n FOR UPDATE SKIP LOCKED"
                ),
                {"n": limit},
            ).scalars()
        ]

    def deliveries_of_closures_on(self, conn: sa.Connection, closure_ids: Sequence[int]) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(
                "SELECT c.id AS closure_id, c.notification_id, d.user_id, d.device_id, d.binding_generation, "
                "d.generation, d.status "
                "FROM push_inbox_closures c "
                "CROSS JOIN LATERAL generate_series(GREATEST(1, c.generation - 20), c.generation) AS g "
                "JOIN push_deliveries d ON d.event_key = 'inbox:' || c.notification_id || ':' || g "
                "JOIN push_devices p ON p.id = d.device_id AND p.user_id = d.user_id "
                "AND p.binding_generation = d.binding_generation AND p.disabled_at IS NULL "
                "LEFT JOIN notifications n ON n.id = c.notification_id AND n.user_id = c.user_id "
                "WHERE c.id = ANY(CAST(:ids AS bigint[])) "
                "AND d.status IN ('queued', 'retry', 'sending', 'sent') "
                "AND (n.id IS NULL OR n.read_at IS NOT NULL OR n.resolved_at IS NOT NULL) "
                "ORDER BY c.id, d.generation"
            ),
            {"ids": list(closure_ids)},
        ).fetchall()
        return [dict(r._mapping) for r in rows]

    def settle_closures_on(self, conn: sa.Connection, *, done: Sequence[int], later: Sequence[int]) -> None:
        conn.execute(
            sa.text("DELETE FROM push_inbox_closures WHERE id = ANY(CAST(:ids AS bigint[]))"), {"ids": list(done)}
        )
        conn.execute(
            sa.text(
                "UPDATE push_inbox_closures SET not_before = now() + interval '30 seconds' "
                "WHERE id = ANY(CAST(:ids AS bigint[]))"
            ),
            {"ids": list(later)},
        )

    def list_stranded(self, *, limit: int, queued_after_s: int) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT d.id, d.arm_generation, d.kind, d.notification_id FROM push_deliveries d "
                    "WHERE ((d.status IN ('queued', 'retry') AND d.updated_at < :queued_before) "
                    "OR (d.status = :sending AND d.claimed_at < :claim_before)) "
                    "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.kind = 'push-deliver' "
                    "AND j.status IN ('queued', 'running') "
                    "AND j.idempotency_key = 'push-deliver:' || d.id || ':' || d.arm_generation) "
                    "ORDER BY d.updated_at LIMIT :n"
                ),
                {
                    "queued_before": now - timedelta(seconds=queued_after_s),
                    "claim_before": now - timedelta(seconds=CLAIM_STALE_S),
                    "sending": SENDING,
                    "n": limit,
                },
            ).fetchall()
        return [
            {
                "id": str(r.id),
                "arm_generation": int(r.arm_generation),
                "kind": r.kind,
                "notification_id": r.notification_id,
            }
            for r in rows
        ]

    def prune_older_than(self, cutoff: datetime, *, batch: int = PRUNE_BATCH) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM push_deliveries WHERE id IN ("
                    "SELECT id FROM push_deliveries WHERE created_at < :cutoff "
                    "AND status NOT IN ('queued', 'retry', 'sending') ORDER BY created_at LIMIT :n)"
                ),
                {"cutoff": cutoff, "n": batch},
            )
        return int(result.rowcount or 0)


class SendScope:
    def __init__(
        self,
        conn: sa.Connection,
        outcome: str,
        row: dict[str, Any] | None = None,
        device: dict[str, Any] | None = None,
        claim_token: str | None = None,
    ) -> None:
        self._conn = conn
        self.outcome = outcome
        self.row = row
        self.device = device
        self.claim_token = claim_token

    def settle(
        self,
        status: str,
        *,
        last_status: int | None = None,
        last_reason: str | None = None,
        apns_id: str | None = None,
    ) -> bool:
        return _settle(
            self._conn,
            self.row["id"],
            status,
            arm_generation=self.row["arm_generation"],
            claim_token=self.claim_token,
            last_status=last_status,
            last_reason=last_reason,
            apns_id=apns_id,
        )

    def recent_inbox_sends(self) -> int:
        return int(
            self._conn.execute(
                sa.text(
                    "SELECT count(*) FROM push_deliveries WHERE device_id = :d AND session_id IS NULL "
                    "AND kind = 'inbox' AND status = 'sent' AND sent_at > :since AND id <> :id"
                ),
                {
                    "d": self.row["device_id"],
                    "since": datetime.now(UTC) - timedelta(seconds=BURST_WINDOW_S),
                    "id": self.row["id"],
                },
            ).scalar()
            or 0
        )

    def disable_device(self, reason: str, *, invalid_since: datetime | None = None) -> bool:
        result = self._conn.execute(
            sa.text(
                "UPDATE push_devices SET disabled_at = :now, disabled_reason = :r "
                "WHERE id = :id AND binding_generation = :g AND disabled_at IS NULL "
                "AND (CAST(:since AS timestamptz) IS NULL OR bound_at <= CAST(:since AS timestamptz))"
            ),
            {
                "now": datetime.now(UTC),
                "r": reason,
                "id": self.device["id"],
                "g": self.row["binding_generation"],
                "since": invalid_since,
            },
        )
        return result.rowcount == 1


def _settle(
    conn: sa.Connection,
    delivery_id: str,
    status: str,
    *,
    arm_generation: int | None,
    claim_token: str | None,
    last_status: int | None,
    last_reason: str | None,
    apns_id: str | None,
) -> bool:
    now = datetime.now(UTC)
    result = conn.execute(
        sa.text(
            "UPDATE push_deliveries SET status = :st, last_status = :ls, last_reason = :lr, "
            "apns_id = COALESCE(:apns, apns_id), updated_at = :now, "
            "sent_at = COALESCE(:sent_at, sent_at) WHERE id = :id AND status <> 'sent' "
            "AND (CAST(:gen AS integer) IS NULL OR arm_generation = CAST(:gen AS integer)) "
            "AND (CAST(:tok AS text) IS NULL OR claim_token = CAST(:tok AS text))"
        ),
        {
            "st": status,
            "ls": last_status,
            "lr": last_reason,
            "apns": apns_id,
            "now": now,
            "sent_at": now if status == SENT else None,
            "id": delivery_id,
            "gen": arm_generation,
            "tok": claim_token,
        },
    )
    return result.rowcount == 1


def _claim(conn: sa.Connection, delivery_id: str, arm_generation: int, coalesce_seconds: int) -> SendScope:
    now = datetime.now(UTC)
    row = conn.execute(
        sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id FOR UPDATE"), {"id": delivery_id}
    ).first()
    if row is None:
        return SendScope(conn, MISSING)
    current = dict(row._mapping)
    if current["arm_generation"] != arm_generation:
        return SendScope(conn, SUPERSEDED, current)
    if not is_claimable(current["status"], current["claimed_at"], now):
        return SendScope(conn, NOT_CLAIMABLE, current)
    device_row = conn.execute(
        sa.text(f"SELECT {_DEVICE_COLUMNS} FROM push_devices WHERE id = :d FOR NO KEY UPDATE"),
        {"d": current["device_id"]},
    ).first()
    device = None if device_row is None else dict(device_row._mapping)
    if (
        device is None
        or device["disabled_at"] is not None
        or device["user_id"] != current["user_id"]
        or device["binding_generation"] != current["binding_generation"]
    ):
        conn.execute(
            sa.text(
                "UPDATE push_deliveries SET status = :st, last_reason = 'binding_changed', updated_at = :now "
                "WHERE id = :id"
            ),
            {"st": STALE, "now": now, "id": delivery_id},
        )
        return SendScope(conn, STALE, current)
    if current["kind"] == "answer" and coalesce_seconds > 0:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"push-coalesce:{current['device_id']}:{current['session_id']}:{current['kind']}"},
        )
        earlier = conn.execute(
            sa.text(
                "SELECT 1 FROM push_deliveries WHERE device_id = :d AND session_id = :s AND kind = :k "
                "AND id <> :id AND status IN ('sending', 'sent') "
                "AND COALESCE(sent_at, claimed_at, updated_at) > :since LIMIT 1"
            ),
            {
                "d": current["device_id"],
                "s": current["session_id"],
                "k": current["kind"],
                "id": delivery_id,
                "since": now - timedelta(seconds=coalesce_seconds),
            },
        ).first()
        if earlier is not None:
            conn.execute(
                sa.text("UPDATE push_deliveries SET status = :st, updated_at = :now WHERE id = :id"),
                {"st": COALESCED, "now": now, "id": delivery_id},
            )
            return SendScope(conn, COALESCED, current)
    token = str(uuid.uuid4())
    updated = conn.execute(
        sa.text(
            "UPDATE push_deliveries SET status = 'sending', attempts = attempts + 1, claimed_at = :now, "
            f"claim_token = :tok, updated_at = :now WHERE id = :id RETURNING {_COLUMNS}"
        ),
        {"now": now, "tok": token, "id": delivery_id},
    ).one()
    return SendScope(conn, CLAIMED, dict(updated._mapping), device, token)
