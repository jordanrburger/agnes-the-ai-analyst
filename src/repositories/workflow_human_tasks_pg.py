from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.workflow_event_webhooks_pg import EVENT_WAITING, enqueue_run_event_in
from src.workflows.errors import NotEligible, TaskClosed, new_id
from src.workflows.fence import Fence, assert_fence
from src.workflows.locks import lock_root


HAND_OVER = "hand_over"
_MAY_ANSWER_SQL = (
    "((t.assignee_user_id = :user AND (t.escalated_to_user_id IS NULL OR t.escalation_mode IS DISTINCT FROM 'hand_over')) "
    "OR t.escalated_to_user_id = :user)"
)


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


def may_answer(row: dict[str, Any], user_id: str) -> bool:
    second = row.get("escalated_to_user_id")
    if second is None:
        return bool(row["assignee_user_id"] == user_id)
    if row.get("escalation_mode") == HAND_OVER:
        return bool(second == user_id)
    return user_id in (row["assignee_user_id"], second)


def may_view(row: dict[str, Any], user_id: str) -> bool:
    return user_id in (row["assignee_user_id"], row.get("escalated_to_user_id"))


class WorkflowHumanTasksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def open(
        self,
        *,
        root_run_id: str,
        run_id: str,
        step_run_id: str,
        step_name: str,
        assignee_user_id: str,
        authority_epoch: int,
        task: str,
        output_schema: dict[str, Any],
        schema_digest: str,
        expires_at: datetime,
        task_parts: list[dict[str, str]] | None = None,
        delivered: bool = False,
        escalate_at: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            return self.open_in(
                conn,
                root_run_id=root_run_id,
                run_id=run_id,
                step_run_id=step_run_id,
                step_name=step_name,
                assignee_user_id=assignee_user_id,
                authority_epoch=authority_epoch,
                task=task,
                output_schema=output_schema,
                schema_digest=schema_digest,
                expires_at=expires_at,
                task_parts=task_parts,
                delivered=delivered,
                escalate_at=escalate_at,
            )

    def open_in(
        self,
        conn: Connection,
        *,
        root_run_id: str,
        run_id: str,
        step_run_id: str,
        step_name: str,
        assignee_user_id: str,
        authority_epoch: int,
        task: str,
        output_schema: dict[str, Any],
        schema_digest: str,
        expires_at: datetime,
        task_parts: list[dict[str, str]] | None = None,
        delivered: bool = False,
        escalate_at: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO workflow_human_tasks (id, root_run_id, run_id, step_run_id, step_name, "
                "assignee_user_id, authority_epoch, task, task_parts, output_schema, schema_digest, expires_at, "
                "state, escalate_at) VALUES (:id, :root, :run, :step_run, :step_name, :assignee, :epoch, :task, "
                "CAST(:parts AS JSONB), CAST(:schema AS JSONB), :digest, :expires, :state, :escalate_at) "
                "ON CONFLICT (step_run_id) DO NOTHING RETURNING id"
            ),
            {
                "id": new_id("wht"),
                "root": root_run_id,
                "run": run_id,
                "step_run": step_run_id,
                "step_name": step_name,
                "assignee": assignee_user_id,
                "epoch": authority_epoch,
                "task": task,
                "parts": json.dumps(task_parts) if task_parts is not None else None,
                "schema": json.dumps(output_schema),
                "digest": schema_digest,
                "expires": expires_at,
                "state": "delivered" if delivered else "open",
                "escalate_at": escalate_at,
            },
        ).first()
        if inserted is not None and not delivered:
            enqueue_run_event_in(conn, root_run_id, EVENT_WAITING)
        row = (
            conn.execute(
                sa.text("SELECT * FROM workflow_human_tasks WHERE step_run_id = :step_run"),
                {"step_run": step_run_id},
            )
            .mappings()
            .one()
        )
        return dict(row), inserted is not None

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_human_tasks WHERE id = :id"), {"id": task_id})
                .mappings()
                .first()
            )

    def for_step(self, step_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_human_tasks WHERE step_run_id = :id"), {"id": step_run_id})
                .mappings()
                .first()
            )

    def answer(
        self,
        task_id: str,
        *,
        user_id: str,
        answer: dict[str, Any],
        now: datetime,
        check: Callable[[dict[str, Any]], None],
        idempotency_key: str | None = None,
        idempotency_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_human_tasks WHERE id = :id"), {"id": task_id}
            ).scalar()
            if root is None:
                raise TaskClosed("no such task")
            lock_root(conn, root)
            row = (
                conn.execute(sa.text("SELECT * FROM workflow_human_tasks WHERE id = :id FOR UPDATE"), {"id": task_id})
                .mappings()
                .first()
            )
            if row is None:
                raise TaskClosed("no such task")
            if not may_answer(dict(row), user_id):
                raise NotEligible("only the person this task was given to may answer it")
            if row["state"] != "open" or row["expires_at"] <= now:
                raise TaskClosed("the task is no longer open")
            check(dict(row))
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_human_tasks SET state = 'answered', answer = CAST(:answer AS JSONB), "
                        "answered_by_user_id = :by, answered_at = :now, idempotency_key = :ikey, "
                        "idempotency_fingerprint = :ifp WHERE id = :id RETURNING *"
                    ),
                    {
                        "id": task_id,
                        "answer": json.dumps(answer),
                        "by": user_id,
                        "now": now,
                        "ikey": idempotency_key,
                        "ifp": idempotency_fingerprint if idempotency_key else None,
                    },
                )
                .mappings()
                .one()
            )
        return dict(updated)

    def escalate(self, task_id: str, *, now: datetime, to_user_id: str | None, mode: str | None) -> bool:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_human_tasks WHERE id = :id"), {"id": task_id}
            ).scalar()
            if root is None:
                return False
            lock_root(conn, root)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_human_tasks SET escalated_at = :now, escalated_to_user_id = :to, "
                    "escalation_mode = :mode WHERE id = :id AND state = 'open' AND escalated_at IS NULL "
                    "AND escalate_at IS NOT NULL AND escalate_at <= :now AND expires_at > :now"
                ),
                {"id": task_id, "now": now, "to": to_user_id, "mode": mode if to_user_id else None},
            )
        return bool(result.rowcount)

    def expire_one(self, task_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_human_tasks WHERE id = :id"), {"id": task_id}
            ).scalar()
            if root is None:
                return False
            lock_root(conn, root)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_human_tasks SET state = 'expired' WHERE id = :id AND state = 'open' "
                    "AND expires_at <= :now"
                ),
                {"id": task_id, "now": now},
            )
        return bool(result.rowcount)

    def expire_due(self, now: datetime) -> int:
        with self._engine.connect() as conn:
            roots = (
                conn.execute(
                    sa.text(
                        "SELECT DISTINCT root_run_id FROM workflow_human_tasks WHERE state = 'open' "
                        "AND expires_at <= :now ORDER BY root_run_id"
                    ),
                    {"now": now},
                )
                .scalars()
                .all()
            )
        total = 0
        for root in roots:
            with self._engine.begin() as conn:
                lock_root(conn, root)
                result = conn.execute(
                    sa.text(
                        "UPDATE workflow_human_tasks SET state = 'expired' WHERE root_run_id = :root "
                        "AND state = 'open' AND expires_at <= :now"
                    ),
                    {"root": root, "now": now},
                )
                total += int(result.rowcount or 0)
        return total

    def cancel_for_step(self, root_run_id: str, step_run_id: str) -> int:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_human_tasks SET state = 'cancelled' WHERE root_run_id = :root "
                    "AND step_run_id = :step AND state = 'open'"
                ),
                {"root": root_run_id, "step": step_run_id},
            )
        return int(result.rowcount or 0)

    def cancel_open_for_root(self, root_run_id: str, *, fence: Fence | None = None) -> int:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_human_tasks SET state = 'cancelled' WHERE root_run_id = :root AND state = 'open'"
                ),
                {"root": root_run_id},
            )
        return int(result.rowcount or 0)

    def pending_for_user(
        self, user_id: str, now: datetime, limit: int = 100, artifact_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT t.*, r.artifact_id, r.mode AS run_mode FROM workflow_human_tasks t "
                    "JOIN workflow_runs r ON r.id = t.run_id WHERE t.state = 'open' AND t.expires_at > :now "
                    "AND " + _MAY_ANSWER_SQL + " AND (CAST(:artifact AS VARCHAR) IS NULL "
                    "OR r.artifact_id = :artifact) ORDER BY t.created_at, t.id LIMIT :limit"
                ),
                {"user": user_id, "now": now, "limit": limit, "artifact": artifact_id},
            ).mappings()
            return [dict(r) for r in rows]

    def context_for(self, task_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT r.artifact_id, r.mode AS run_mode FROM workflow_human_tasks t "
                        "JOIN workflow_runs r ON r.id = t.run_id WHERE t.id = :id"
                    ),
                    {"id": task_id},
                )
                .mappings()
                .first()
            )

    def answerers(self, root_run_id: str, step_names: list[str]) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT answered_by_user_id FROM workflow_human_tasks WHERE root_run_id = :root "
                    "AND state = 'answered' AND answered_by_user_id IS NOT NULL "
                    "AND step_name = ANY(CAST(:names AS VARCHAR[]))"
                ),
                {"root": root_run_id, "names": list(step_names)},
            ).scalars()
            return [str(r) for r in rows]

    def closed_with_open_notice(self, limit: int = 200) -> dict[str, list[str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT t.id, t.state FROM workflow_human_tasks t WHERE t.state <> 'open' AND EXISTS ("
                    "SELECT 1 FROM notifications n WHERE n.kind = 'workflow_task' AND n.target_type = 'workflow_task' "
                    "AND n.target_id = t.id AND n.resolved_at IS NULL) ORDER BY t.id LIMIT :limit"
                ),
                {"limit": limit},
            ).all()
        grouped: dict[str, list[str]] = {}
        for task_id, state in rows:
            grouped.setdefault(state, []).append(task_id)
        return grouped
