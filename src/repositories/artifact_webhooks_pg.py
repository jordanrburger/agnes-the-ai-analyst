"""Artifact change webhooks — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0154_artifacts_live_data``, model
``src.models.artifacts.ArtifactWebhook``. Spec:
``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §3.

``signing_key`` is the HMAC key deliveries are signed with. It is shown to
the owner once at creation and must never leave the service again — the
service's ``public_webhook`` strips it from every row it returns.

:meth:`record_failure` bumps a counter and deliberately does NOT flip
``active``: an endpoint that has been down for an hour and one that is gone
forever look identical from here, and silently disabling a subscriber the
owner still wants is worse than delivering to a dead URL. Deactivation is
the owner's call, made with the counter in front of them.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts.ids import prefixed


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    events = row.get("events")
    if isinstance(events, str):
        row["events"] = json.loads(events)
    return row


class ArtifactWebhooksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(
        self,
        artifact_id: str,
        *,
        url: str,
        signing_key: str,
        events: list[str],
        created_by: str,
        cap: int | None = None,
        webhook_id: str | None = None,
        auth_header_name: str | None = None,
        auth_header_value_enc: bytes | None = None,
    ) -> dict[str, Any] | None:
        """Register one webhook; ``None`` when ``cap`` is already reached.

        The per-artifact cap is the service's business rule (it answers a
        friendly quota error, which a DB constraint cannot produce), but it
        is ENFORCED here: counting and inserting in separate transactions let
        two concurrent creates both take the last slot. A transaction-scoped
        advisory lock per artifact serializes creates, so the count and the
        insert below see the same set of rows."""
        webhook_id = webhook_id or prefixed("awh")
        with self._engine.begin() as conn:
            if cap is not None:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_webhooks:' || CAST(:pid AS TEXT)))"),
                    {"pid": artifact_id},
                )
                count = conn.execute(
                    sa.text("SELECT COUNT(*) FROM artifact_webhooks WHERE artifact_id = :pid"),
                    {"pid": artifact_id},
                ).scalar_one()
                if int(count) >= int(cap):
                    return None
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO artifact_webhooks
                          (id, artifact_id, url, signing_key, events, created_by,
                           auth_header_name, auth_header_value_enc)
                        VALUES (:id, :pid, :url, :hash, CAST(:events AS JSONB), :by, :hname, :henc)
                        RETURNING *
                        """
                    ),
                    {
                        "id": webhook_id,
                        "pid": artifact_id,
                        "url": url,
                        "hash": signing_key,
                        "events": json.dumps(list(events)),
                        "by": created_by,
                        "hname": auth_header_name,
                        "henc": auth_header_value_enc,
                    },
                )
                .mappings()
                .one()
            )
        return _row(row)  # type: ignore[return-value]

    def get(self, webhook_id: str) -> dict[str, Any] | None:
        """One webhook by id, unscoped — used by the delivery worker, which
        only ever has the id it was enqueued with."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_webhooks WHERE id = :id"), {"id": webhook_id})
                .mappings()
                .first()
            )
        return _row(row)

    def list(self, artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM artifact_webhooks WHERE artifact_id = :pid ORDER BY created_at, id"),
                    {"pid": artifact_id},
                )
                .mappings()
                .all()
            )
        return [r for r in (_row(m) for m in rows) if r is not None]

    def subscribed_on(
        self, conn: Connection, artifact_ids: Sequence[str], event: str, happened_at: datetime
    ) -> Sequence[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, artifact_id FROM artifact_webhooks WHERE artifact_id = ANY(:ids) AND active "
                    "AND events @> CAST(:event AS JSONB) AND created_at <= :happened_at "
                    "ORDER BY artifact_id, created_at, id"
                ),
                {"ids": list(artifact_ids), "event": json.dumps([event]), "happened_at": happened_at},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def delete(self, artifact_id: str, webhook_id: str) -> bool:
        """Scoped to its artifact on purpose: a webhook id is only ever
        meaningful for the artifact it was registered on, so a manager of one
        artifact cannot delete another's by guessing an id."""
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM artifact_webhooks WHERE artifact_id = :pid AND id = :id"),
                {"pid": artifact_id, "id": webhook_id},
            ).rowcount
        return bool(deleted)

    def record_failure(self, webhook_id: str) -> int:
        """Bump and return the failure counter. Unknown id returns ``0``:
        the delivery worker races with a manager deleting the row, and a
        bookkeeping write losing that race is not an error."""
        with self._engine.begin() as conn:
            value = conn.execute(
                sa.text("UPDATE artifact_webhooks SET failures = failures + 1 WHERE id = :id RETURNING failures"),
                {"id": webhook_id},
            ).scalar()
        return int(value or 0)

    def record_success(self, webhook_id: str) -> None:
        """Reset the consecutive-failure counter after a successful delivery."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_webhooks SET failures = 0 WHERE id = :id"),
                {"id": webhook_id},
            )

    def disable(self, webhook_id: str) -> None:
        """Flip ``active`` off after ``webhook_max_failures`` consecutive
        delivery failures. The owner's own delete remains the only way to
        remove the row; this only stops further delivery attempts."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_webhooks SET active = FALSE WHERE id = :id"),
                {"id": webhook_id},
            )
