from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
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
    "arm_generation, claim_token"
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

    def mark_opened(self, delivery_id: str, *, user_id: str, token_jti: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE push_deliveries d SET first_opened_at = COALESCE(d.first_opened_at, :now) "
                    "FROM push_devices v WHERE d.id = :id AND d.user_id = :u AND d.kind <> 'retract' "
                    "AND d.claimed_at IS NOT NULL AND v.id = d.device_id AND v.user_id = :u "
                    "AND v.token_jti = :jti AND v.binding_generation = d.binding_generation "
                    "AND v.disabled_at IS NULL"
                ),
                {"id": delivery_id, "u": user_id, "jti": token_jti, "now": datetime.now(UTC)},
            )
        return result.rowcount == 1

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
