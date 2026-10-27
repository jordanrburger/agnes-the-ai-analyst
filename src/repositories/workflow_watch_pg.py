from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.workflows.locks import lock_workflow

MAX_FAILURES_LIMIT = 20
STREAK_WINDOW = 50


class WorkflowWatchPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def streak_candidates(self, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT w.artifact_id FROM workflows w JOIN workflow_runs r "
                    "ON r.artifact_id = w.artifact_id AND r.parent_run_id IS NULL AND r.mode = 'live' "
                    "AND r.state = 'failed' WHERE w.paused_at IS NULL "
                    "AND (w.failure_streak_reset_at IS NULL OR r.finished_at > w.failure_streak_reset_at) "
                    "ORDER BY w.artifact_id LIMIT :limit"
                ),
                {"limit": limit},
            )
            return [str(r[0]) for r in rows]

    def pause_on_failure_streak(self, artifact_id: str, default_max: int) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            workflow = (
                conn.execute(
                    sa.text("SELECT paused_at, failure_streak_reset_at, owner_user_id FROM workflows WHERE artifact_id = :id"),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            if workflow is None or workflow["paused_at"] is not None:
                return None
            runs = (
                conn.execute(
                    sa.text(
                        "SELECT state, activation_id FROM workflow_runs WHERE artifact_id = :id "
                        "AND parent_run_id IS NULL AND mode = 'live' AND state IN ('failed', 'succeeded') "
                        "AND (CAST(:reset AS TIMESTAMPTZ) IS NULL OR finished_at > CAST(:reset AS TIMESTAMPTZ)) "
                        "ORDER BY finished_at DESC, created_at DESC LIMIT :window"
                    ),
                    {"id": artifact_id, "reset": workflow["failure_streak_reset_at"], "window": STREAK_WINDOW},
                )
                .mappings()
                .all()
            )
            streak = 0
            for run in runs:
                if run["state"] != "failed":
                    break
                streak += 1
            if streak == 0:
                return None
            threshold = self._threshold(conn, runs[0]["activation_id"], default_max)
            if streak < threshold:
                return None
            from src.repositories import workflow_authority_repo

            paused = workflow_authority_repo().pause_workflow_in(
                conn,
                artifact_id,
                "failure_threshold",
                actor_user_id=workflow["owner_user_id"],
                reset_failure_streak=True,
            )
            if not paused["changed"]:
                return None
            return {"streak": streak, "threshold": threshold}

    @staticmethod
    def _threshold(conn: Any, activation_id: str, default_max: int) -> int:
        raw = conn.execute(
            sa.text(
                "SELECT v.definition -> 'watch' ->> 'max_failures' FROM workflow_activations a "
                "JOIN workflow_versions v ON v.artifact_id = a.artifact_id AND v.version_number = a.version_number "
                "WHERE a.id = :id"
            ),
            {"id": activation_id},
        ).scalar()
        try:
            value = int(raw) if raw is not None else default_max
        except ValueError:
            value = default_max
        return max(1, min(value, MAX_FAILURES_LIMIT))

    def due_owners(self, cutoff: datetime, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT w.owner_user_id FROM workflow_watch_items i "
                    "JOIN workflows w ON w.artifact_id = i.artifact_id "
                    "WHERE i.handled_at IS NULL AND i.created_at <= :cutoff AND w.owner_user_id IS NOT NULL "
                    "ORDER BY w.owner_user_id LIMIT :limit"
                ),
                {"cutoff": cutoff, "limit": limit},
            )
            return [str(r[0]) for r in rows]

    def open_items(self, owner_user_id: str, cutoff: datetime, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT i.run_id, i.artifact_id, i.outcome, i.created_at, r.state AS run_state, r.error, "
                    "w.paused_reason, a.title FROM workflow_watch_items i "
                    "JOIN workflows w ON w.artifact_id = i.artifact_id "
                    "JOIN workflow_runs r ON r.id = i.run_id "
                    "LEFT JOIN artifacts a ON a.id = i.artifact_id "
                    "WHERE w.owner_user_id = :owner AND i.handled_at IS NULL AND i.created_at <= :cutoff "
                    "ORDER BY i.created_at, i.run_id LIMIT :limit"
                ),
                {"owner": owner_user_id, "cutoff": cutoff, "limit": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def failed_steps(self, run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not run_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT run_id, step_path, state, attempts FROM workflow_step_runs "
                    "WHERE run_id = ANY(CAST(:ids AS VARCHAR[])) AND state IN ('failed', 'blocked') "
                    "ORDER BY run_id, step_path"
                ),
                {"ids": run_ids},
            ).mappings()
            out: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                out.setdefault(str(row["run_id"]), []).append(dict(row))
            return out

    def mark_handled(self, run_ids: list[str], cutoff: datetime) -> int:
        if not run_ids:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_watch_items SET handled_at = CURRENT_TIMESTAMP "
                    "WHERE run_id = ANY(CAST(:ids AS VARCHAR[])) AND handled_at IS NULL AND created_at <= :cutoff"
                ),
                {"ids": run_ids, "cutoff": cutoff},
            )
            return int(result.rowcount)

    def drop_stale(self, older_than: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_watch_items SET handled_at = CURRENT_TIMESTAMP "
                    "WHERE handled_at IS NULL AND created_at < :older"
                ),
                {"older": older_than},
            )
            return int(result.rowcount)

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM workflow_watch_items WHERE run_id = :id"), {"id": run_id})
                .mappings()
                .first()
            )
            return dict(row) if row else None
