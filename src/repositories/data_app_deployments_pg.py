from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_SUMMARY_COLUMNS = (
    "id, app_id, sha, mode, ref, trigger, triggered_by, started_at, finished_at, state, error, rollback_of, "
    "approval_state, note"
)
_FULL_COLUMNS = f"{_SUMMARY_COLUMNS}, deploy_check, log_tail"


class DataAppDeploymentsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def begin(
        self,
        *,
        app_id: str,
        sha: str,
        mode: str,
        ref: str,
        trigger: str,
        triggered_by: str,
        rollback_of: str | None,
        keep: int,
    ) -> dict[str, Any]:
        deployment_id = uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:app_id, 1))"), {"app_id": app_id})
            conn.execute(
                sa.text(
                    "UPDATE data_app_deployments SET state = 'failed', finished_at = now(), "
                    "error = 'superseded by a later deploy before its readiness was confirmed' "
                    "WHERE app_id = :app_id AND state = 'deploying'"
                ),
                {"app_id": app_id},
            )
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        INSERT INTO data_app_deployments
                          (id, app_id, sha, mode, ref, trigger, triggered_by, rollback_of)
                        VALUES
                          (:id, :app_id, :sha, :mode, :ref, :trigger, :triggered_by, :rollback_of)
                        RETURNING {_SUMMARY_COLUMNS}
                        """
                    ),
                    {
                        "id": deployment_id,
                        "app_id": app_id,
                        "sha": sha,
                        "mode": mode,
                        "ref": ref,
                        "trigger": trigger,
                        "triggered_by": triggered_by,
                        "rollback_of": rollback_of,
                    },
                )
                .mappings()
                .one()
            )
            conn.execute(
                sa.text(
                    """
                    DELETE FROM data_app_deployments
                    WHERE app_id = :app_id
                      AND id NOT IN (
                        SELECT id FROM data_app_deployments
                        WHERE app_id = :app_id
                        ORDER BY started_at DESC, id DESC
                        LIMIT :keep
                      )
                    """
                ),
                {"app_id": app_id, "keep": max(keep, 1)},
            )
        return dict(row)

    def finish(
        self,
        deployment_id: str,
        *,
        state: str,
        sha: str | None = None,
        error: str = "",
        deploy_check: dict[str, Any] | None = None,
        log_tail: str = "",
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE data_app_deployments SET
                          state = :state,
                          sha = COALESCE(:sha, sha),
                          error = :error,
                          deploy_check = CAST(:deploy_check AS JSONB),
                          log_tail = :log_tail,
                          finished_at = now()
                        WHERE id = :id
                        RETURNING {_SUMMARY_COLUMNS}
                        """
                    ),
                    {
                        "id": deployment_id,
                        "state": state,
                        "sha": sha,
                        "error": error,
                        "deploy_check": json.dumps(deploy_check) if deploy_check is not None else None,
                        "log_tail": log_tail,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None and state == "succeeded":
                conn.execute(
                    sa.text(
                        """
                        UPDATE data_app_deployments SET state = 'superseded'
                        WHERE app_id = :app_id AND mode = :mode AND state = 'succeeded' AND id <> :id
                        """
                    ),
                    {"app_id": row["app_id"], "mode": row["mode"], "id": deployment_id},
                )
        return dict(row) if row else None

    def list_for_app(self, app_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SUMMARY_COLUMNS} FROM data_app_deployments WHERE app_id = :app_id "
                        "ORDER BY started_at DESC, id DESC LIMIT :limit"
                    ),
                    {"app_id": app_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def get(self, app_id: str, deployment_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_FULL_COLUMNS} FROM data_app_deployments WHERE app_id = :app_id AND id = :id"),
                    {"app_id": app_id, "id": deployment_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def latest(self, app_id: str) -> dict[str, Any] | None:
        rows = self.list_for_app(app_id, limit=1)
        return rows[0] if rows else None

    def approve(self, app_id: str, deployment_id: str, note: str | None = None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE data_app_deployments SET approval_state = 'final', note = COALESCE(:note, note)
                        WHERE app_id = :app_id AND id = :id AND state IN ('succeeded', 'superseded')
                        RETURNING {_SUMMARY_COLUMNS}
                        """
                    ),
                    {"app_id": app_id, "id": deployment_id, "note": note},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def unapprove(self, app_id: str, deployment_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE data_app_deployments SET approval_state = 'draft'
                        WHERE app_id = :app_id AND id = :id AND approval_state = 'final'
                        RETURNING {_SUMMARY_COLUMNS}
                        """
                    ),
                    {"app_id": app_id, "id": deployment_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_note(self, app_id: str, deployment_id: str, note: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE data_app_deployments SET note = :note
                        WHERE app_id = :app_id AND id = :id
                        RETURNING {_SUMMARY_COLUMNS}
                        """
                    ),
                    {"app_id": app_id, "id": deployment_id, "note": note},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def delete_for_app(self, app_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_app_deployments WHERE app_id = :app_id"), {"app_id": app_id}
            )
        return result.rowcount or 0
