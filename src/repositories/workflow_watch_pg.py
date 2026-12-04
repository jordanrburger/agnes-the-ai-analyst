from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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

    def streak_candidates(self, limit: int, default_max: int, skip_owner: str | None = None) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "WITH runs AS ("
                    "SELECT r.artifact_id, r.state, r.activation_id, ROW_NUMBER() OVER ("
                    "PARTITION BY r.artifact_id ORDER BY r.finished_at DESC, r.created_at DESC) AS rn "
                    "FROM workflow_runs r JOIN workflows w ON w.artifact_id = r.artifact_id "
                    "WHERE r.parent_run_id IS NULL AND r.mode = 'live' AND r.state IN ('failed', 'succeeded') "
                    "AND COALESCE(r.error_code, '') NOT IN ('not_sent', 'activation_replaced') "
                    "AND w.paused_at IS NULL AND (w.failure_streak_reset_at IS NULL "
                    "OR (r.finished_at > w.failure_streak_reset_at AND r.created_at > w.failure_streak_reset_at))), "
                    "streaks AS (SELECT artifact_id, "
                    "COALESCE(MIN(rn) FILTER (WHERE state = 'succeeded'), COUNT(*) + 1) - 1 AS streak "
                    "FROM runs GROUP BY artifact_id) "
                    "SELECT s.artifact_id FROM streaks s "
                    "JOIN runs latest ON latest.artifact_id = s.artifact_id AND latest.rn = 1 "
                    "JOIN workflow_activations a ON a.id = latest.activation_id "
                    "LEFT JOIN workflow_versions v ON v.artifact_id = a.artifact_id "
                    "AND v.version_number = a.version_number "
                    "JOIN workflows sw ON sw.artifact_id = s.artifact_id "
                    "WHERE sw.owner_user_id IS DISTINCT FROM CAST(:skip_owner AS VARCHAR) "
                    "AND s.streak > 0 AND s.streak >= LEAST(GREATEST(CASE "
                    "WHEN v.definition -> 'watch' ->> 'max_failures' ~ '^-?[0-9]{1,6}$' "
                    "THEN (v.definition -> 'watch' ->> 'max_failures')::int ELSE CAST(:default_max AS INTEGER) END, 1), :limit_max) "
                    "ORDER BY s.artifact_id LIMIT :limit"
                ),
                {"limit": limit, "default_max": default_max, "limit_max": MAX_FAILURES_LIMIT, "skip_owner": skip_owner},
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
                        "AND COALESCE(error_code, '') NOT IN ('not_sent', 'activation_replaced') "
                        "AND (CAST(:reset AS TIMESTAMPTZ) IS NULL OR (finished_at > CAST(:reset AS TIMESTAMPTZ) "
                        "AND created_at > CAST(:reset AS TIMESTAMPTZ))) "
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

    def instance_candidates(self, owner_user_id: str, sources: tuple[str, ...], limit: int) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT w.artifact_id FROM workflows w WHERE w.owner_user_id = :owner AND (("
                    "w.paused_at IS NOT NULL AND w.paused_reason = 'failure_threshold') OR EXISTS ("
                    "SELECT 1 FROM workflow_runs r WHERE r.artifact_id = w.artifact_id AND r.parent_run_id IS NULL "
                    "AND r.mode = 'live' AND r.state IN ('failed', 'blocked', 'outcome_unknown') "
                    "AND r.error_at > COALESCE(w.failure_streak_reset_at, '-infinity'::timestamptz) "
                    "AND r.error_at > COALESCE((SELECT MAX(s.finished_at) FROM workflow_runs s "
                    "WHERE s.artifact_id = w.artifact_id AND s.parent_run_id IS NULL AND s.mode = 'live' "
                    "AND s.state = 'succeeded'), '-infinity'::timestamptz))) "
                    "UNION SELECT split_part(n.target_id, ':', 2) FROM notifications n "
                    "WHERE n.kind = 'service_problem' AND n.resolved_at IS NULL "
                    "AND split_part(n.target_id, ':', 1) = ANY(CAST(:sources AS VARCHAR[])) "
                    "ORDER BY 1 LIMIT :limit"
                ),
                {"owner": owner_user_id, "sources": list(sources), "limit": limit},
            )
            return [str(r[0]) for r in rows]

    @contextmanager
    def evaluation_lock(self, artifact_id: str) -> Iterator[None]:
        with self._engine.connect() as conn:
            key = f"workflow-instance-watch:{artifact_id}"
            conn.execute(sa.text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), {"k": key})
            try:
                yield
            finally:
                conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), {"k": key})

    def instance_state(
        self, artifact_id: str, owner_user_id: str, pauses: Callable[[str | None], bool]
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            workflow = (
                conn.execute(
                    sa.text(
                        "SELECT w.owner_user_id, w.paused_at, w.paused_reason, w.failure_streak_reset_at, "
                        "a.title, a.status, x.id AS activation_id, x.activated_at FROM workflows w "
                        "JOIN artifacts a ON a.id = w.artifact_id LEFT JOIN LATERAL (SELECT y.id, y.activated_at "
                        "FROM workflow_activations y WHERE y.artifact_id = w.artifact_id AND y.state = 'active' "
                        "ORDER BY y.activated_at DESC LIMIT 1) x ON TRUE WHERE w.artifact_id = :id"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            if (
                workflow is None
                or workflow["owner_user_id"] != owner_user_id
                or workflow["status"] == "trashed"
                or workflow["activated_at"] is None
            ):
                return {"event": "retired", "paused_now": False, "title": workflow["title"] if workflow else None}
            latest = (
                conn.execute(
                    sa.text(
                        "SELECT id, state, error, error_code, error_at, activation_id FROM workflow_runs "
                        "WHERE artifact_id = :id "
                        "AND parent_run_id IS NULL AND mode = 'live' AND error_at IS NOT NULL "
                        "AND state IN ('failed', 'blocked', 'outcome_unknown') ORDER BY error_at DESC LIMIT 1"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
            succeeded_at = conn.execute(
                sa.text(
                    "SELECT last_succeeded_at FROM workflow_run_history WHERE artifact_id = :id"
                ),
                {"id": artifact_id},
            ).scalar()
            state = {
                "title": workflow["title"],
                "paused_reason": workflow["paused_reason"] if workflow["paused_at"] is not None else None,
                "fresh_since": max(t for t in (succeeded_at, workflow["activated_at"]) if t is not None),
                "event": "none",
                "paused_now": False,
            }
            reset = workflow["failure_streak_reset_at"]
            if succeeded_at is not None and (latest is None or succeeded_at > latest["error_at"]):
                return {**state, "event": "success"}
            if (
                latest is None
                or (reset is not None and latest["error_at"] <= reset)
                or (latest["state"] != "outcome_unknown" and latest["activation_id"] != workflow["activation_id"])
            ):
                return state
            state.update(event=latest["state"], code=latest["error_code"], error=latest["error"], run_id=latest["id"])
            if latest["state"] != "outcome_unknown" and workflow["paused_at"] is None and pauses(latest["error_code"]):
                from src.repositories import workflow_authority_repo

                paused = workflow_authority_repo().pause_workflow_in(
                    conn,
                    artifact_id,
                    "failure_threshold",
                    actor_user_id=owner_user_id,
                    reset_failure_streak=True,
                )
                state["paused_now"] = bool(paused["changed"])
                state["paused_reason"] = "failure_threshold"
            return state

    def due_owners(self, cutoff: datetime, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT w.owner_user_id FROM workflow_watch_items i "
                    "JOIN workflows w ON w.artifact_id = i.artifact_id "
                    "JOIN artifacts a ON a.id = i.artifact_id AND a.import_state IS NULL "
                    "WHERE i.handled_at IS NULL AND i.created_at <= :cutoff AND w.owner_user_id IS NOT NULL "
                    "ORDER BY w.owner_user_id LIMIT :limit"
                ),
                {"cutoff": cutoff, "limit": limit},
            )
            return [str(r[0]) for r in rows]

    _ITEMS = (
        "SELECT i.run_id, i.artifact_id, i.outcome, i.created_at, i.batch_key, i.generation, r.state AS run_state, r.error, "
        "w.paused_reason, a.title, a.status AS artifact_status FROM workflow_watch_items i "
        "JOIN workflows w ON w.artifact_id = i.artifact_id "
        "JOIN workflow_runs r ON r.id = i.run_id "
        "JOIN artifacts a ON a.id = i.artifact_id AND a.import_state IS NULL "
        "WHERE w.owner_user_id = :owner AND i.handled_at IS NULL "
    )

    def claim_batches(
        self, owner_user_id: str, cutoff: datetime, limit: int, max_unfinished: int
    ) -> list[tuple[str, list[dict[str, Any]]]]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"workflow-watch:{owner_user_id}"})
            keys = [
                str(r[0])
                for r in conn.execute(
                    sa.text(
                        "SELECT i.batch_key FROM workflow_watch_items i "
                        "JOIN workflows w ON w.artifact_id = i.artifact_id "
                        "JOIN artifacts a ON a.id = i.artifact_id AND a.import_state IS NULL "
                        "WHERE w.owner_user_id = :owner AND i.handled_at IS NULL AND i.batch_key IS NOT NULL "
                        "GROUP BY i.batch_key ORDER BY MAX(COALESCE(i.last_attempt_at, '-infinity'::timestamptz)), "
                        "MIN(i.created_at), i.batch_key LIMIT :n"
                    ),
                    {"owner": owner_user_id, "n": max_unfinished},
                )
            ]
            ids = [
                str(r[0])
                for r in conn.execute(
                    sa.text(
                        "SELECT i.run_id FROM workflow_watch_items i "
                        "JOIN workflows w ON w.artifact_id = i.artifact_id "
                        "WHERE w.owner_user_id = :owner AND i.handled_at IS NULL AND i.batch_key IS NULL "
                        "AND i.created_at <= :cutoff ORDER BY i.created_at, i.run_id LIMIT :limit"
                    ),
                    {"owner": owner_user_id, "cutoff": cutoff, "limit": limit},
                )
            ]
            if ids:
                fresh = uuid.uuid4().hex
                conn.execute(
                    sa.text(
                        "UPDATE workflow_watch_items SET batch_key = :key "
                        "WHERE run_id = ANY(CAST(:ids AS VARCHAR[]))"
                    ),
                    {"key": fresh, "ids": ids},
                )
                keys.append(fresh)
            batches = []
            if keys:
                conn.execute(
                    sa.text(
                        "UPDATE workflow_watch_items SET last_attempt_at = CURRENT_TIMESTAMP "
                        "WHERE batch_key = ANY(CAST(:keys AS VARCHAR[]))"
                    ),
                    {"keys": keys},
                )
            for key in keys:
                rows = conn.execute(
                    sa.text(self._ITEMS + "AND i.batch_key = :key ORDER BY i.created_at, i.run_id"),
                    {"owner": owner_user_id, "key": key},
                ).mappings()
                batches.append((key, [dict(r) for r in rows]))
            return batches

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

    def mark_handled(self, delivered: list[tuple[str, int]], cutoff: datetime) -> int:
        if not delivered:
            return 0
        with self._engine.begin() as conn:
            total = 0
            for run_id, generation in delivered:
                result = conn.execute(
                    sa.text(
                        "UPDATE workflow_watch_items SET handled_at = CURRENT_TIMESTAMP "
                        "WHERE run_id = :id AND generation = :generation AND handled_at IS NULL "
                        "AND created_at <= :cutoff"
                    ),
                    {"id": run_id, "generation": generation, "cutoff": cutoff},
                )
                total += int(result.rowcount)
            return total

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
