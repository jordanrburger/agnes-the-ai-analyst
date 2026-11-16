from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = "root_run_id, invocation_key, job_run_id, artifact_id, app_id, app_slug, job_name, created_at, settled_at"


class LinkExists(Exception):
    pass


def insert_link_in(
    conn: Connection,
    *,
    root_run_id: str,
    invocation_key: str,
    job_run_id: str,
    artifact_id: str,
    app_id: str,
    app_slug: str,
    job_name: str,
) -> None:
    created = conn.execute(
        sa.text(
            "INSERT INTO workflow_job_links (root_run_id, invocation_key, job_run_id, artifact_id, app_id, app_slug, "
            "job_name) VALUES (:root, :key, :job_run, :artifact, :app, :slug, :job) "
            "ON CONFLICT (root_run_id, invocation_key) DO NOTHING RETURNING job_run_id"
        ),
        {
            "root": root_run_id,
            "key": invocation_key,
            "job_run": job_run_id,
            "artifact": artifact_id,
            "app": app_id,
            "slug": app_slug,
            "job": job_name,
        },
    ).first()
    if created is None:
        raise LinkExists(invocation_key)


class WorkflowJobLinksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, root_run_id: str, invocation_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM workflow_job_links WHERE root_run_id = :root AND invocation_key = :key"
                    ),
                    {"root": root_run_id, "key": invocation_key},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def settle(self, root_run_id: str, invocation_key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE workflow_job_links SET settled_at = CURRENT_TIMESTAMP "
                    "WHERE root_run_id = :root AND invocation_key = :key AND settled_at IS NULL"
                ),
                {"root": root_run_id, "key": invocation_key},
            )

    def instance_job_run_ids(self, job_run_ids: list[str], owner_user_id: str) -> set[str]:
        if not job_run_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT l.job_run_id FROM workflow_job_links l "
                    "JOIN workflow_runs r ON r.id = l.root_run_id AND r.artifact_id = l.artifact_id "
                    "JOIN workflows w ON w.artifact_id = l.artifact_id "
                    "WHERE l.job_run_id = ANY(CAST(:runs AS VARCHAR[])) "
                    "AND r.mode = 'live' AND w.owner_user_id = :owner"
                ),
                {"runs": job_run_ids, "owner": owner_user_id},
            )
            return {str(row[0]) for row in rows}
