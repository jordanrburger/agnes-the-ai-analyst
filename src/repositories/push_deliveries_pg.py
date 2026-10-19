from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.push.statuses import CLAIMED, COALESCED, MISSING, NOT_CLAIMABLE, QUEUED, RETRY, SENT

LEDGER_RETENTION = timedelta(days=30)
PRUNE_BATCH = 100

_COLUMNS = (
    "id, event_key, kind, user_id, device_id, binding_generation, session_id, target_id, expires_at, "
    "status, attempts, apns_id, last_status, last_reason, created_at, updated_at, sent_at"
)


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
    ) -> str | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM push_deliveries WHERE id IN ("
                    "SELECT id FROM push_deliveries WHERE created_at < :cutoff ORDER BY created_at LIMIT :n)"
                ),
                {"cutoff": now - LEDGER_RETENTION, "n": PRUNE_BATCH},
            )
            row = conn.execute(
                sa.text(
                    "INSERT INTO push_deliveries (id, event_key, kind, user_id, device_id, binding_generation, "
                    "session_id, target_id, expires_at, status, attempts, created_at, updated_at) "
                    "VALUES (:id, :ek, :kind, :u, :d, :g, :s, :t, :exp, 'queued', 0, :now, :now) "
                    "ON CONFLICT (event_key, device_id) DO UPDATE SET status = 'queued', attempts = 0, "
                    "binding_generation = EXCLUDED.binding_generation, expires_at = EXCLUDED.expires_at, "
                    "last_reason = NULL, updated_at = EXCLUDED.updated_at "
                    "WHERE push_deliveries.status = 'suppressed_present' "
                    "RETURNING id"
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
        return None if row is None else str(row.id)

    def get(self, delivery_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id"), {"id": delivery_id}
            ).first()
        return None if row is None else dict(row._mapping)

    def claim_for_send(self, delivery_id: str, *, coalesce_seconds: int) -> tuple[str, dict[str, Any] | None]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM push_deliveries WHERE id = :id FOR UPDATE"), {"id": delivery_id}
            ).first()
            if row is None:
                return MISSING, None
            current = dict(row._mapping)
            if current["status"] not in (QUEUED, RETRY):
                return NOT_CLAIMABLE, current
            if current["kind"] == "answer" and coalesce_seconds > 0:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                    {"k": f"push-coalesce:{current['device_id']}:{current['session_id']}:{current['kind']}"},
                )
                earlier = conn.execute(
                    sa.text(
                        "SELECT 1 FROM push_deliveries WHERE device_id = :d AND session_id = :s AND kind = :k "
                        "AND id <> :id AND status IN ('sending', 'sent') "
                        "AND COALESCE(sent_at, updated_at) > :since LIMIT 1"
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
                        sa.text("UPDATE push_deliveries SET status = 'coalesced', updated_at = :now WHERE id = :id"),
                        {"now": now, "id": delivery_id},
                    )
                    return COALESCED, current
            updated = conn.execute(
                sa.text(
                    "UPDATE push_deliveries SET status = 'sending', attempts = attempts + 1, updated_at = :now "
                    f"WHERE id = :id RETURNING {_COLUMNS}"
                ),
                {"now": now, "id": delivery_id},
            ).one()
        return CLAIMED, dict(updated._mapping)

    def settle(
        self,
        delivery_id: str,
        status: str,
        *,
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
                    "sent_at = COALESCE(:sent_at, sent_at) WHERE id = :id AND status <> 'sent'"
                ),
                {
                    "st": status,
                    "ls": last_status,
                    "lr": last_reason,
                    "apns": apns_id,
                    "now": now,
                    "sent_at": now if status == SENT else None,
                    "id": delivery_id,
                },
            )
