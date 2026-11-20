from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

FINISHED_STATES = ("delivered", "dead", "discarded")


class ServiceProblemPostsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def enqueue_claimed(
        self, *, source: str, event_keys: list[str], body: str, token: str, lease_seconds: int
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO service_problem_posts (id, source, event_keys, body, attempts, claim_token, "
                        "next_attempt_at) VALUES (:id, :source, CAST(:keys AS JSONB), :body, 1, :token, "
                        "CURRENT_TIMESTAMP + make_interval(secs => :lease)) RETURNING *"
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "source": source,
                        "keys": json.dumps(event_keys),
                        "body": body,
                        "token": token,
                        "lease": lease_seconds,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def claim_next(self, lease_seconds: int, token: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE service_problem_posts p SET claim_token = :token, attempts = p.attempts + 1, "
                        "next_attempt_at = CURRENT_TIMESTAMP + make_interval(secs => :lease) "
                        "WHERE p.id = (SELECT q.id FROM service_problem_posts q WHERE q.state = 'pending' "
                        "AND q.next_attempt_at <= CURRENT_TIMESTAMP ORDER BY q.created_at, q.id LIMIT 1 "
                        "FOR UPDATE SKIP LOCKED) RETURNING p.*"
                    ),
                    {"lease": lease_seconds, "token": token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def retry(self, post_id: str, token: str, next_attempt_at: datetime, error: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE service_problem_posts SET next_attempt_at = :next, last_error = :error, "
                    "claim_token = NULL WHERE id = :id AND claim_token = :token AND state = 'pending'"
                ),
                {"id": post_id, "token": token, "next": next_attempt_at, "error": error},
            )
        return bool(result.rowcount)

    def finish(self, post_id: str, token: str, state: str, error: str | None = None) -> bool:
        if state not in FINISHED_STATES:
            raise ValueError(f"a post finishes as one of {FINISHED_STATES}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE service_problem_posts SET state = :state, last_error = :error, claim_token = NULL, "
                    "finished_at = CURRENT_TIMESTAMP WHERE id = :id AND claim_token = :token AND state = 'pending'"
                ),
                {"id": post_id, "token": token, "state": state, "error": error},
            )
        return bool(result.rowcount)

    def prune(self, keep_days: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM service_problem_posts WHERE state <> 'pending' "
                    "AND finished_at < CURRENT_TIMESTAMP - make_interval(days => :days)"
                ),
                {"days": keep_days},
            )
        return int(result.rowcount or 0)

    def last_queued_at(self, source: str, event_keys: Sequence[str]) -> dict[str, datetime]:
        if not event_keys:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT k.event_key, max(p.created_at) FROM service_problem_posts p "
                    "CROSS JOIN LATERAL jsonb_array_elements_text(p.event_keys) AS k(event_key) "
                    "WHERE p.source = :source AND k.event_key = ANY(CAST(:keys AS text[])) GROUP BY k.event_key"
                ),
                {"source": source, "keys": list(event_keys)},
            ).all()
        return {str(key): at for key, at in rows}

    def get(self, post_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM service_problem_posts WHERE id = :id"), {"id": post_id})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None
