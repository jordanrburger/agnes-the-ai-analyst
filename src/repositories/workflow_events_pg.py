from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.workflows.errors import WorkflowError
from src.workflows.fence import Fence, assert_fence

CURSOR_KINDS = ("text", "number", "timestamp")
EVENT_LOCK_CLASS = 0x5746454B
RESERVED_SOURCE_PREFIX = "agnes:"
ARTIFACT_WRITE_SOURCE = "agnes:artifact.update"

_NEWER = {
    "number": "CAST(EXCLUDED.cursor_value AS numeric) > CAST(workflow_cursors.cursor_value AS numeric)",
    "timestamp": "CAST(EXCLUDED.cursor_value AS timestamptz) > CAST(workflow_cursors.cursor_value AS timestamptz)",
    "text": "EXCLUDED.cursor_value > workflow_cursors.cursor_value",
}


class WorkflowEventsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def observe(
        self,
        *,
        artifact_id: str,
        source: str,
        event_key: str,
        revision: str,
        run_id: str | None,
        fence: Fence | None = None,
    ) -> str:
        if source.startswith(RESERVED_SOURCE_PREFIX):
            raise WorkflowError(f"event sources starting with {RESERVED_SOURCE_PREFIX!r} are reserved")
        params = {"a": artifact_id, "s": source, "k": event_key, "rev": revision, "run": run_id}
        with self._engine.begin() as conn:
            assert_fence(conn, fence)
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO workflow_event_keys (artifact_id, source, event_key, revision, first_run_id, "
                    "last_run_id) VALUES (:a, :s, :k, :rev, :run, :run) ON CONFLICT DO NOTHING RETURNING event_key"
                ),
                params,
            ).first()
            first = inserted is not None
            conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_event_keys WHERE artifact_id = :a AND source = :s AND event_key = :k "
                    "FOR UPDATE"
                ),
                params,
            ).first()
            added = conn.execute(
                sa.text(
                    "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id) "
                    "VALUES (:a, :s, :k, :rev, :run) ON CONFLICT DO NOTHING RETURNING revision"
                ),
                params,
            ).first()
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_keys SET last_seen_at = CURRENT_TIMESTAMP, last_run_id = :run, "
                    "revision = CASE WHEN CAST(:added AS BOOLEAN) THEN :rev ELSE revision END "
                    "WHERE artifact_id = :a AND source = :s AND event_key = :k"
                ),
                {**params, "added": added is not None},
            )
        if added is None:
            return "unchanged"
        return "new" if first else "revised"

    @staticmethod
    def _lock_event(conn: Any, artifact_id: str, source: str, key: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(:class_id, hashtext(CAST(:key AS TEXT)))"),
            {"class_id": EVENT_LOCK_CLASS, "key": f"{artifact_id}|{source}|{key}"},
        )

    def record_artifact_write_in(
        self, conn: Any, *, workflow_artifact_id: str, invocation_id: str, version_number: int, run_id: str | None
    ) -> None:
        self._lock_event(conn, workflow_artifact_id, ARTIFACT_WRITE_SOURCE, invocation_id)
        conn.execute(
            sa.text(
                "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id, "
                "notified_at) SELECT CAST(:a AS VARCHAR), CAST(:s AS VARCHAR), CAST(:k AS VARCHAR), CAST(:rev AS VARCHAR), "
                "CAST(:run AS VARCHAR), CURRENT_TIMESTAMP WHERE NOT EXISTS (SELECT 1 FROM "
                "workflow_event_revisions WHERE artifact_id = :a AND source = :s AND event_key = :k) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "a": workflow_artifact_id,
                "s": ARTIFACT_WRITE_SOURCE,
                "k": invocation_id,
                "rev": str(int(version_number)),
                "run": run_id,
            },
        )

    def artifact_write(self, workflow_artifact_id: str, invocation_id: str) -> int | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT revision FROM workflow_event_revisions WHERE artifact_id = :a AND source = :s "
                    "AND event_key = :k ORDER BY first_seen_at LIMIT 1"
                ),
                {"a": workflow_artifact_id, "s": ARTIFACT_WRITE_SOURCE, "k": invocation_id},
            ).scalar()
        return int(value) if isinstance(value, str) and value.isascii() and value.isdigit() else None

    def claim_notification(self, *, artifact_id: str, source: str, event_key: str, revision: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_event_revisions SET notified_at = CURRENT_TIMESTAMP WHERE artifact_id = :a "
                    "AND source = :s AND event_key = :k AND revision = :rev AND notified_at IS NULL "
                    "RETURNING revision"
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
        self, *, artifact_id: str, source: str, scope: str, value: str, run_id: str | None, kind: str = "text"
    ) -> dict[str, Any]:
        if kind not in CURSOR_KINDS:
            raise WorkflowError(f"unknown cursor kind {kind!r}")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('workflow_cursor:' || :a || ':' || :s || ':' || :c))"),
                {"a": artifact_id, "s": source, "c": scope},
            )
            existing = conn.execute(
                sa.text("SELECT kind FROM workflow_cursors WHERE artifact_id = :a AND source = :s AND scope = :c"),
                {"a": artifact_id, "s": source, "c": scope},
            ).scalar()
            if existing is not None and existing != kind:
                raise WorkflowError(f"this cursor is {existing}, not {kind}")
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_cursors (artifact_id, source, scope, kind, cursor_value, "
                        "updated_by_run_id) VALUES (:a, :s, :c, :kind, :v, :run) "
                        "ON CONFLICT (artifact_id, source, scope) DO UPDATE SET "
                        "cursor_value = EXCLUDED.cursor_value, updated_by_run_id = EXCLUDED.updated_by_run_id, "
                        f"updated_at = CURRENT_TIMESTAMP WHERE {_NEWER[kind]} RETURNING *"
                    ),
                    {"a": artifact_id, "s": source, "c": scope, "kind": kind, "v": value, "run": run_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else {}
