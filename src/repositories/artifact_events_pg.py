from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts.ids import prefixed

SEQUENCER_LOCK_KEY = "artifact_events:sequencer"
SEQUENCE_BATCH = 500

_EVENT_COLUMNS = (
    "id, position, event_id, artifact_id, kind, audience, actor_user_id, actor_agent_id, target_user_id, "
    "thread_id, comment_id, source_ref, detail, created_at, positioned_at"
)


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    detail = row.get("detail")
    if isinstance(detail, str):
        row["detail"] = json.loads(detail)
    return row


class ArtifactEventsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def insert(self, conn: Connection, event: dict[str, Any]) -> str:
        event_id = prefixed("evt")
        conn.execute(
            sa.text(
                """
                INSERT INTO artifact_events
                  (event_id, artifact_id, kind, audience, actor_user_id, actor_agent_id, target_user_id,
                   thread_id, comment_id, source_ref, detail, created_at)
                VALUES (:event_id, :artifact_id, :kind, :audience, :actor_user_id, :actor_agent_id, :target_user_id,
                        :thread_id, :comment_id, :source_ref, CAST(:detail AS JSONB), clock_timestamp())
                """
            ),
            {
                "event_id": event_id,
                "artifact_id": event["artifact_id"],
                "kind": event["kind"],
                "audience": event["audience"],
                "actor_user_id": event.get("actor_user_id"),
                "actor_agent_id": event.get("actor_agent_id"),
                "target_user_id": event.get("target_user_id"),
                "thread_id": event.get("thread_id"),
                "comment_id": event.get("comment_id"),
                "source_ref": event.get("source_ref"),
                "detail": json.dumps(event.get("detail") or {}),
            },
        )
        return event_id

    def assign_positions(self, limit: int = SEQUENCE_BATCH) -> int:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": SEQUENCER_LOCK_KEY})
            ids = (
                conn.execute(
                    sa.text("SELECT id FROM artifact_events WHERE position IS NULL ORDER BY id LIMIT :n"),
                    {"n": int(limit)},
                )
                .scalars()
                .all()
            )
            for event_id in ids:
                conn.execute(
                    sa.text(
                        "UPDATE artifact_events SET position = nextval('artifact_event_position_seq'), "
                        "positioned_at = clock_timestamp() WHERE id = :id"
                    ),
                    {"id": event_id},
                )
        return len(ids)

    def has_unpositioned(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM artifact_events WHERE position IS NULL)")).scalar()
            )

    def candidates_for_user(self, user_id: str, *, after_position: int, scan_limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""
                    SELECT {_EVENT_COLUMNS} FROM (
                      (SELECT e.* FROM artifact_events e
                         JOIN artifact_follows f ON f.artifact_id = e.artifact_id AND f.user_id = :uid
                        WHERE e.audience = 'followers'
                          AND e.position > :after
                          AND f.state = 'active'
                          AND f.created_at <= e.positioned_at
                          AND (f.expires_at IS NULL OR e.positioned_at < f.expires_at)
                          AND NOT EXISTS (SELECT 1 FROM artifacts x WHERE x.id = e.artifact_id AND x.import_state IS NOT NULL)
                        ORDER BY e.position
                        LIMIT :scan)
                      UNION ALL
                      (SELECT e.* FROM artifact_events e
                        WHERE e.audience = 'recipient'
                          AND e.target_user_id = :uid
                          AND NOT EXISTS (SELECT 1 FROM artifacts x WHERE x.id = e.artifact_id AND x.import_state IS NOT NULL)
                          AND e.position > :after
                          AND NOT EXISTS (
                            SELECT 1 FROM artifact_follows s
                             WHERE s.user_id = :uid AND s.artifact_id = e.artifact_id
                               AND s.state = 'suppressed' AND s.state_changed_at >= e.positioned_at)
                        ORDER BY e.position
                        LIMIT :scan)
                    ) merged
                    ORDER BY position
                    LIMIT :scan
                    """
                ),
                {"uid": user_id, "after": int(after_position), "scan": int(scan_limit)},
            ).mappings()
            return [_row(r) for r in rows]

    def newest_position(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text("SELECT COALESCE(MAX(position), 0) FROM artifact_events")).scalar_one())

    def purge_older_than(
        self,
        cutoff: datetime,
        ceiling: datetime,
        include_groups: Iterable[str] = (),
        exclude_groups: Iterable[str] = (),
        include_wins: bool = False,
    ) -> int:
        from src.repositories.artifact_follows_pg import audience_clause

        clause, params = audience_clause("pa.user_id", include_groups, exclude_groups, include_wins)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM artifact_events e WHERE e.created_at < :cutoff AND e.position IS NOT NULL "
                    "AND (e.created_at < :ceiling OR NOT EXISTS ("
                    "SELECT 1 FROM personal_agents pa JOIN users u ON u.id = pa.user_id "
                    "WHERE u.active AND e.position > pa.checkpoint_position "
                    "AND (e.target_user_id = pa.user_id OR EXISTS (SELECT 1 FROM artifact_follows f "
                    "WHERE f.user_id = pa.user_id AND f.artifact_id = e.artifact_id AND f.state = 'active')) "
                    "AND (EXISTS (SELECT 1 FROM personal_agent_batches b WHERE b.user_id = pa.user_id "
                    "AND b.state IN ('claimed', 'running', 'deferred')) "
                    f"OR pa.state = 'paused' OR NOT ({clause}))))"
                ),
                {"cutoff": cutoff, "ceiling": ceiling, **params},
            )
            return int(result.rowcount or 0)
