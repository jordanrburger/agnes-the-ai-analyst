from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class WorkflowEventsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def observe(self, *, artifact_id: str, source: str, event_key: str, revision: str, run_id: str | None) -> str:
        params = {"a": artifact_id, "s": source, "k": event_key, "rev": revision, "run": run_id}
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO workflow_event_keys (artifact_id, source, event_key, revision, first_run_id, "
                    "last_run_id) VALUES (:a, :s, :k, :rev, :run, :run) ON CONFLICT DO NOTHING RETURNING event_key"
                ),
                params,
            ).first()
            if inserted is not None:
                return "new"
            current = conn.execute(
                sa.text(
                    "SELECT revision FROM workflow_event_keys WHERE artifact_id = :a AND source = :s AND event_key = :k "
                    "FOR UPDATE"
                ),
                params,
            ).scalar()
            if current == revision:
                conn.execute(
                    sa.text(
                        "UPDATE workflow_event_keys SET last_seen_at = CURRENT_TIMESTAMP, last_run_id = :run "
                        "WHERE artifact_id = :a AND source = :s AND event_key = :k"
                    ),
                    params,
                )
                return "unchanged"
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_keys SET revision = :rev, notified_at = NULL, "
                    "last_seen_at = CURRENT_TIMESTAMP, last_run_id = :run "
                    "WHERE artifact_id = :a AND source = :s AND event_key = :k"
                ),
                params,
            )
            return "revised"

    def claim_notification(self, *, artifact_id: str, source: str, event_key: str, revision: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_event_keys SET notified_at = CURRENT_TIMESTAMP WHERE artifact_id = :a "
                    "AND source = :s AND event_key = :k AND revision = :rev AND notified_at IS NULL "
                    "RETURNING event_key"
                ),
                {"a": artifact_id, "s": source, "k": event_key, "rev": revision},
            ).first()
        return row is not None

    def get_cursor(self, artifact_id: str, source: str, scope: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT cursor_value FROM workflow_cursors WHERE artifact_id = :a AND source = :s AND scope = :c"
                ),
                {"a": artifact_id, "s": source, "c": scope},
            ).scalar()

    def advance_cursor(
        self, *, artifact_id: str, source: str, scope: str, value: str, run_id: str | None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_cursors (artifact_id, source, scope, cursor_value, updated_by_run_id) "
                        "VALUES (:a, :s, :c, :v, :run) ON CONFLICT (artifact_id, source, scope) DO UPDATE SET "
                        "cursor_value = EXCLUDED.cursor_value, updated_by_run_id = EXCLUDED.updated_by_run_id, "
                        "updated_at = CURRENT_TIMESTAMP WHERE workflow_cursors.cursor_value < EXCLUDED.cursor_value "
                        "RETURNING *"
                    ),
                    {"a": artifact_id, "s": source, "c": scope, "v": value, "run": run_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else {}
