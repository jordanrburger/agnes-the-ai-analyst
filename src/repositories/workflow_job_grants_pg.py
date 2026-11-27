from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.workflows.locks import lock_workflow


class WorkflowJobGrantsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT g.workflow_artifact_id AS artifact_id, g.app_id, a.slug AS app_slug, g.job_name, "
                        "g.service_account_id, g.granted_by, g.granted_at FROM workflow_job_grants g "
                        "JOIN data_apps a ON a.id = g.app_id WHERE g.workflow_artifact_id = :a"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    @staticmethod
    def held_in(conn: Any, artifact_id: str, app_id: str, job_name: str) -> bool:
        return (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_job_grants WHERE workflow_artifact_id = :a AND app_id = :app "
                    "AND job_name = :job"
                ),
                {"a": artifact_id, "app": app_id, "job": job_name},
            ).first()
            is not None
        )

    def put(self, *, artifact_id: str, app_id: str, job_name: str, service_account_id: str, granted_by: str) -> None:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            self.put_in(
                conn,
                artifact_id=artifact_id,
                app_id=app_id,
                job_name=job_name,
                service_account_id=service_account_id,
                granted_by=granted_by,
            )

    @staticmethod
    def put_in(
        conn: Any, *, artifact_id: str, app_id: str, job_name: str, service_account_id: str, granted_by: str
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_job_grants (workflow_artifact_id, app_id, job_name, service_account_id, "
                "granted_by) VALUES (:a, :app, :job, :sa, :by) ON CONFLICT (workflow_artifact_id) DO UPDATE SET "
                "app_id = EXCLUDED.app_id, job_name = EXCLUDED.job_name, "
                "service_account_id = EXCLUDED.service_account_id, granted_by = EXCLUDED.granted_by, "
                "granted_at = CURRENT_TIMESTAMP"
            ),
            {"a": artifact_id, "app": app_id, "job": job_name, "sa": service_account_id, "by": granted_by},
        )

    def delete(self, artifact_id: str) -> bool:
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            result = conn.execute(
                sa.text("DELETE FROM workflow_job_grants WHERE workflow_artifact_id = :a"), {"a": artifact_id}
            )
        return bool(result.rowcount)
