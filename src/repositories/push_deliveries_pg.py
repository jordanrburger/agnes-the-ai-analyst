from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.push.statuses import (
    CLAIM_STALE_S,
    CLAIMED,
    COALESCED,
    MISSING,
    NOT_CLAIMABLE,
    PRUNE_BATCH,
    SENDING,
    SENT,
    STALE,
    SUPERSEDED,
    is_claimable,
)

_COLUMNS = (
    "id, event_key, kind, user_id, device_id, binding_generation, session_id, target_id, expires_at, "
    "status, attempts, apns_id, last_status, last_reason, created_at, updated_at, sent_at, claimed_at, "
    "arm_generation"
)
_DEVICE_COLUMNS = "id, user_id, token_jti, topic, environment, device_token, binding_generation, disabled_at"


class PushDeliveriesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def enqueue(
        self,
        *,
        event_key: str,
        kind: str,
        user_id: str,
        device_id: str,
        binding_generation: int,
        session_id: str,
        target_id: str | None,
        expires_at: datetime | None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO push_deliveries (id, event_key, kind, user_id, device_id, binding_generation, "
                    "session_id, target_id, expires_at, status, attempts, created_at, updated_at, arm_generation) "
                    "VALUES (:id, :ek, :kind, :u, :d, :g, :s, :t, :exp, 'queued', 0, :now, :now, 0) "
                    "ON CONFLICT (event_key, device_id) DO UPDATE SET status = 'queued', attempts = 0, "
                    "binding_generation = EXCLUDED.binding_generation, expires_at = EXCLUDED.expires_at, "
                    "last_reason = NULL, claimed_at = NULL, updated_at = EXCLUDED.updated_at, "
                    "arm_generation = push_deliveries.arm_generation + 1 "
                    "WHERE push_deliveries.status = 'suppressed_present' "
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
                    "now": now,
                },
            ).first()
        return None if row is None else {"id": str(row.id), "arm_generation": int(row.arm_generation)}

    def get(self, delivery_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id"), {"id": delivery_id}
            ).first()
        return None if row is None else dict(row._mapping)

    def claim_for_send(
        self, delivery_id: str, *, arm_generation: int, coalesce_seconds: int
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id FOR UPDATE"), {"id": delivery_id}
            ).first()
            if row is None:
                return MISSING, None, None
            current = dict(row._mapping)
            if current["arm_generation"] != arm_generation:
                return SUPERSEDED, current, None
            if not is_claimable(current["status"], current["claimed_at"], now):
                return NOT_CLAIMABLE, current, None
            device_row = conn.execute(
                sa.text(f"SELECT {_DEVICE_COLUMNS} FROM push_devices WHERE id = :d FOR UPDATE"),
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
                return STALE, current, None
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
                    return COALESCED, current, None
            updated = conn.execute(
                sa.text(
                    "UPDATE push_deliveries SET status = 'sending', attempts = attempts + 1, claimed_at = :now, "
                    f"updated_at = :now WHERE id = :id RETURNING {_COLUMNS}"
                ),
                {"now": now, "id": delivery_id},
            ).one()
        return CLAIMED, dict(updated._mapping), device

    def settle(
        self,
        delivery_id: str,
        status: str,
        *,
        arm_generation: int | None = None,
        last_status: int | None = None,
        last_reason: str | None = None,
        apns_id: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE push_deliveries SET status = :st, last_status = :ls, last_reason = :lr, "
                    "apns_id = COALESCE(:apns, apns_id), updated_at = :now, "
                    "sent_at = COALESCE(:sent_at, sent_at) WHERE id = :id AND status <> 'sent' "
                    "AND (CAST(:gen AS integer) IS NULL OR arm_generation = CAST(:gen AS integer))"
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
                },
            )

    def list_stranded(self, *, limit: int, queued_after_s: int) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT d.id, d.arm_generation FROM push_deliveries d "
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
        return [{"id": str(r.id), "arm_generation": int(r.arm_generation)} for r in rows]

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
