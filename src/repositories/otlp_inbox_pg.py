from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_ERROR_CHARS = 2000


@dataclass(frozen=True)
class InboxRow:
    id: int
    received_at: datetime
    signal: str
    token_id: str | None
    user_id: str
    folder: str | None
    encoding: str | None
    body: bytes
    attempts: int
    claim_token: str


class OtlpInboxPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def add(
        self,
        *,
        signal: str,
        token_id: str | None,
        user_id: str,
        folder: str | None,
        encoding: str | None,
        body: bytes,
        received_at: datetime | None = None,
    ) -> int:
        at = (received_at or datetime.now(UTC)).astimezone(UTC)
        with self._engine.begin() as conn:
            conn.execute(sa.text("set local synchronous_commit = on"))
            return conn.execute(
                sa.text(
                    "insert into otlp_inbox "
                    "(received_at, signal, token_id, user_id, folder, encoding, body, size_bytes, next_attempt_at) "
                    "values (:at, :signal, :token, :user, :folder, :encoding, :body, :size, now()) returning id"
                ),
                {
                    "at": at,
                    "signal": signal,
                    "token": token_id,
                    "user": user_id,
                    "folder": folder,
                    "encoding": encoding,
                    "body": body,
                    "size": len(body),
                },
            ).scalar_one()

    def pending_bytes(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("select coalesce(sum(size_bytes), 0) from otlp_inbox where state = 'pending'")
                ).scalar_one()
            )

    def claim(self, *, limit: int, lease_seconds: int, max_bytes: int | None = None) -> list[InboxRow]:
        token = uuid.uuid4().hex
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.text(
                    "with picked as materialized ("
                    "select id, size_bytes from otlp_inbox where state = 'pending' and next_attempt_at <= now() "
                    "and (claimed_until is null or claimed_until < now()) "
                    "order by id limit :limit for update skip locked), "
                    "kept as (select id from (select id, sum(size_bytes) over (order by id) - size_bytes as before "
                    "from picked) as p "
                    "where cast(:max_bytes as bigint) is null or before < cast(:max_bytes as bigint)) "
                    "update otlp_inbox i set attempts = i.attempts + 1, claim_token = :token, "
                    "claimed_until = now() + make_interval(secs => :lease) "
                    "from kept where i.id = kept.id "
                    "returning i.id, i.received_at, i.signal, i.token_id, i.user_id, i.folder, i.encoding, "
                    "i.body, i.attempts"
                ),
                {"limit": limit, "token": token, "lease": lease_seconds, "max_bytes": max_bytes},
            ).all()
        return sorted(
            (
                InboxRow(
                    id=row.id,
                    received_at=row.received_at,
                    signal=row.signal,
                    token_id=row.token_id,
                    user_id=row.user_id,
                    folder=row.folder,
                    encoding=row.encoding,
                    body=bytes(row.body),
                    attempts=row.attempts,
                    claim_token=token,
                )
                for row in rows
            ),
            key=lambda row: row.id,
        )

    def renew(self, row: InboxRow, lease_seconds: int) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        "update otlp_inbox set claimed_until = now() + make_interval(secs => :lease) "
                        "where id = :id and claim_token = :token and state = 'pending'"
                    ),
                    {"id": row.id, "token": row.claim_token, "lease": lease_seconds},
                ).rowcount
                == 1
            )

    def delete_claimed_in(self, conn: Connection, row: InboxRow) -> bool:
        return self.delete_claimed_many_in(conn, [row]) == 1

    def delete_claimed_many_in(self, conn: Connection, rows: Sequence[InboxRow]) -> int:
        return conn.execute(
            sa.text(
                "delete from otlp_inbox i "
                "using unnest(cast(:ids as bigint[]), cast(:tokens as text[])) as c(id, token) "
                "where i.id = c.id and i.claim_token = c.token and i.state = 'pending'"
            ),
            {"ids": [row.id for row in rows], "tokens": [row.claim_token for row in rows]},
        ).rowcount

    def discard(self, row: InboxRow) -> bool:
        with self._engine.begin() as conn:
            return self.delete_claimed_in(conn, row)

    def abandon(self, row: InboxRow) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        "update otlp_inbox set claim_token = null, claimed_until = null, "
                        "attempts = greatest(attempts - 1, 0) "
                        "where id = :id and claim_token = :token and state = 'pending'"
                    ),
                    {"id": row.id, "token": row.claim_token},
                ).rowcount
                == 1
            )

    def release(self, row: InboxRow, *, error: str, retry_in_seconds: int) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        "update otlp_inbox set claim_token = null, claimed_until = null, last_error = :error, "
                        "next_attempt_at = now() + make_interval(secs => :delay) "
                        "where id = :id and claim_token = :token and state = 'pending'"
                    ),
                    {
                        "id": row.id,
                        "token": row.claim_token,
                        "error": error[:_ERROR_CHARS],
                        "delay": retry_in_seconds,
                    },
                ).rowcount
                == 1
            )

    def fail(self, row: InboxRow, *, reason: str, error: str, version: str) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        "update otlp_inbox set state = 'failed', failed_reason = :reason, failed_at = now(), "
                        "failed_version = :version, last_error = :error, claim_token = null, claimed_until = null "
                        "where id = :id and claim_token = :token and state = 'pending'"
                    ),
                    {
                        "id": row.id,
                        "token": row.claim_token,
                        "reason": reason,
                        "version": version,
                        "error": error[:_ERROR_CHARS],
                    },
                ).rowcount
                == 1
            )

    def requeue_failed(self, version: str) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text(
                    "update otlp_inbox set state = 'pending', attempts = 0, next_attempt_at = now(), "
                    "failed_reason = null, failed_at = null "
                    "where state = 'failed' and failed_version is distinct from :version"
                ),
                {"version": version},
            ).rowcount

    def expire_failed(self, before: datetime) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text("delete from otlp_inbox where state = 'failed' and received_at < :before"),
                {"before": before},
            ).rowcount

    def status(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            pending = conn.execute(
                sa.text(
                    "select count(*) as n_rows, coalesce(sum(size_bytes), 0) as n_bytes, "
                    "min(received_at) as oldest, max(received_at) as newest "
                    "from otlp_inbox where state = 'pending'"
                )
            ).one()
            failed = conn.execute(
                sa.text(
                    "select coalesce(failed_reason, 'unknown') as reason, count(*) as n "
                    "from otlp_inbox where state = 'failed' group by 1 order by 1"
                )
            ).all()
        oldest = pending.oldest
        return {
            "pending_rows": pending.n_rows,
            "pending_bytes": int(pending.n_bytes),
            "oldest_pending_at": oldest,
            "newest_pending_at": pending.newest,
            "oldest_pending_age_seconds": (datetime.now(UTC) - oldest).total_seconds() if oldest else None,
            "failed": {row.reason: row.n for row in failed},
        }
