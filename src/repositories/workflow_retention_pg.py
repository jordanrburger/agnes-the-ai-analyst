from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

KEEP_NEWEST_PER_WORKFLOW = 50
BATCH = 1000
MAX_BATCHES = 50

_OPEN = "('queued', 'running', 'waiting_for_approval', 'blocked', 'outcome_unknown')"
_TERMINAL = "('rejected', 'failed', 'cancelled', 'succeeded')"

_ELIGIBLE = f"""
WITH ranked AS (
    SELECT r.id, r.artifact_id, r.state, r.finished_at, r.owner_user_id,
           row_number() OVER (PARTITION BY r.artifact_id, r.mode ORDER BY r.created_at DESC, r.id DESC) AS newest
    FROM workflow_runs r
    WHERE r.parent_run_id IS NULL
),
eligible AS (
    SELECT k.id, k.artifact_id, k.finished_at FROM ranked k
    WHERE k.newest > :keep
      AND k.state IN {_TERMINAL}
      AND k.finished_at IS NOT NULL
      AND (
        (CAST(:all_before AS TIMESTAMPTZ) IS NOT NULL AND k.finished_at < CAST(:all_before AS TIMESTAMPTZ))
        OR (
          CAST(:instance_before AS TIMESTAMPTZ) IS NOT NULL
          AND k.owner_user_id = :instance_owner
          AND k.finished_at < CAST(:instance_before AS TIMESTAMPTZ)
        )
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_runs c WHERE c.root_run_id = k.id AND c.state IN {_OPEN}
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_runs o
        WHERE (o.seeded_from_run_id = k.id OR o.replayed_from_run_id = k.id) AND o.state IN {_OPEN}
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_budget_reservations b
        WHERE b.root_run_id = k.id AND b.state IN ('reserved', 'unknown')
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_step_runs s JOIN workflow_runs c ON c.id = s.run_id
        WHERE c.root_run_id = k.id AND (s.decision ->> 'stop_unconfirmed') = 'true'
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_watch_items w WHERE w.run_id = k.id AND w.handled_at IS NULL
      )
      AND NOT EXISTS (
        SELECT 1 FROM workflow_event_outbox e WHERE e.root_run_id = k.id AND e.state = 'queued'
      )
)
"""
_RECORDED = (
    "EXISTS (SELECT 1 FROM audit_log a WHERE a.resource = g.artifact_id AND a.action = 'workflow.run.finish' "
    "AND a.params ->> 'run_id' = g.id)"
)
_UNRECORDED = f"{_ELIGIBLE} SELECT g.id FROM eligible g WHERE NOT {_RECORDED} ORDER BY g.finished_at LIMIT :batch"
_DELETE = (
    f"{_ELIGIBLE}, victims AS (SELECT g.id FROM eligible g WHERE {_RECORDED} ORDER BY g.finished_at LIMIT :batch) "
    "DELETE FROM workflow_runs WHERE id IN (SELECT id FROM victims)"
)


class WorkflowRetentionPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _params(all_before: datetime | None, instance_before: datetime | None, instance_owner_id: str | None) -> dict:
        return {
            "keep": KEEP_NEWEST_PER_WORKFLOW,
            "all_before": all_before,
            "instance_before": instance_before,
            "instance_owner": instance_owner_id,
            "batch": BATCH,
        }

    def unrecorded_runs(
        self, *, all_before: datetime | None, instance_before: datetime | None, instance_owner_id: str | None
    ) -> list[str]:
        if all_before is None and (instance_before is None or instance_owner_id is None):
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_UNRECORDED), self._params(all_before, instance_before, instance_owner_id))
            return [str(row[0]) for row in rows]

    def prune_finished_runs(
        self,
        *,
        all_before: datetime | None,
        instance_before: datetime | None,
        instance_owner_id: str | None,
    ) -> int:
        if all_before is None and (instance_before is None or instance_owner_id is None):
            return 0
        pruned = 0
        for _ in range(MAX_BATCHES):
            with self._engine.begin() as conn:
                deleted = conn.execute(
                    sa.text(_DELETE), self._params(all_before, instance_before, instance_owner_id)
                ).rowcount
            pruned += int(deleted or 0)
            if not deleted or deleted < BATCH:
                break
        return pruned
