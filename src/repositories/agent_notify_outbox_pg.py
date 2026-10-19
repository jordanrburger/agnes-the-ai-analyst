from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "key, user_id, title, url, thread_session_id, state, attempts, claim_token, lease_until, "
    "next_attempt_at, last_error, remote_ref, created_at, sent_at"
)
SETTLED_STATES = ("sent", "failed", "unknown", "skipped")
ERROR_MAX_CHARS = 200


class AgentNotifyOutboxPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def enqueue_on(
        self, conn: Connection, *, key: str, user_id: str, title: str, url: str | None, thread_session_id: str
    ) -> bool:
        result = conn.execute(
            sa.text(
                "INSERT INTO agent_notify_outbox (key, user_id, title, url, thread_session_id) "
                "VALUES (:key, :uid, :title, :url, :thread) ON CONFLICT (key) DO NOTHING"
            ),
            {"key": key, "uid": user_id, "title": title, "url": url, "thread": thread_session_id},
        )
        return bool(result.rowcount)

    def get(self, key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_notify_outbox WHERE key = :key"), {"key": key})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def claim_due(self, *, limit: int, lease: timedelta, now: datetime) -> list[dict[str, Any]]:
        claimed: list[dict[str, Any]] = []
        with self._engine.begin() as conn:
            keys = [
                str(r[0])
                for r in conn.execute(
                    sa.text(
                        "SELECT key FROM agent_notify_outbox WHERE state = 'pending' AND next_attempt_at <= :now "
                        "ORDER BY next_attempt_at, key LIMIT :limit FOR UPDATE SKIP LOCKED"
                    ),
                    {"now": now, "limit": limit},
                )
            ]
            for key in keys:
                row = (
                    conn.execute(
                        sa.text(
                            "UPDATE agent_notify_outbox SET state = 'sending', attempts = attempts + 1, "
                            "claim_token = :token, lease_until = :lease WHERE key = :key AND state = 'pending' "
                            f"RETURNING {_COLUMNS}"
                        ),
                        {"key": key, "token": uuid4().hex, "lease": now + lease},
                    )
                    .mappings()
                    .first()
                )
                if row is not None:
                    claimed.append(dict(row))
        return claimed

    def expired_claims(self, *, limit: int, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM agent_notify_outbox WHERE state = 'sending' AND lease_until < :now "
                    "ORDER BY lease_until LIMIT :limit"
                ),
                {"now": now, "limit": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def settle_on(
        self,
        conn: Connection,
        key: str,
        claim_token: str,
        *,
        state: str,
        error: str | None = None,
        remote_ref: str | None = None,
        retry_at: datetime | None = None,
        sent_at: datetime | None = None,
    ) -> bool:
        if state not in (*SETTLED_STATES, "pending"):
            raise ValueError(f"cannot settle into {state}")
        result = conn.execute(
            sa.text(
                "UPDATE agent_notify_outbox SET state = :state, last_error = :error, "
                "remote_ref = COALESCE(:ref, remote_ref), sent_at = :sent_at, "
                "next_attempt_at = COALESCE(:retry_at, next_attempt_at), claim_token = NULL, lease_until = NULL "
                "WHERE key = :key AND claim_token = :token AND state = 'sending'"
            ),
            {
                "key": key,
                "token": claim_token,
                "state": state,
                "error": error[:ERROR_MAX_CHARS] if error else None,
                "ref": remote_ref,
                "sent_at": sent_at,
                "retry_at": retry_at,
            },
        )
        return bool(result.rowcount)
