from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from src.workflows.errors import WorkflowError

WORKFLOW_LOCK_CLASS = 0x5746574B
ROOT_RUN_LOCK_CLASS = 0x57465254


def lock_root(conn: Any, root_run_id: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(:class_id, hashtext(CAST(:key AS TEXT)))"),
        {"class_id": ROOT_RUN_LOCK_CLASS, "key": root_run_id},
    )


def lock_workflow(conn: Any, artifact_id: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(:class_id, hashtext(CAST(:key AS TEXT)))"),
        {"class_id": WORKFLOW_LOCK_CLASS, "key": artifact_id},
    )


def root_of_run(conn: Any, run_id: str) -> str | None:
    return conn.execute(sa.text("SELECT root_run_id FROM workflow_runs WHERE id = :id"), {"id": run_id}).scalar()


def require_root_of_run(conn: Any, run_id: str) -> str:
    root = root_of_run(conn, run_id)
    if root is None:
        raise WorkflowError("no such run")
    return root


def root_of_invocation(conn: Any, invocation_id: str) -> str:
    root = conn.execute(
        sa.text("SELECT root_run_id FROM workflow_invocations WHERE id = :id"), {"id": invocation_id}
    ).scalar()
    if root is None:
        raise WorkflowError("no such invocation")
    return root


def run_chain_ids(conn: Any, run_id: str) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            sa.text(
                "WITH RECURSIVE chain AS (SELECT id, parent_run_id FROM workflow_runs WHERE id = :run "
                "UNION ALL SELECT r.id, r.parent_run_id FROM workflow_runs r "
                "JOIN chain c ON r.id = c.parent_run_id) SELECT id FROM chain"
            ),
            {"run": run_id},
        )
    ]


def share_chain_workflows(conn: Any, run_ids: list[str]) -> None:
    conn.execute(
        sa.text(
            "SELECT artifact_id FROM workflows WHERE artifact_id IN (SELECT artifact_id FROM workflow_runs "
            "WHERE id = ANY(CAST(:ids AS VARCHAR[]))) ORDER BY artifact_id FOR SHARE"
        ),
        {"ids": run_ids},
    ).all()
