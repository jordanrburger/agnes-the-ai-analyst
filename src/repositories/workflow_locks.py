from __future__ import annotations

from typing import Any

import sqlalchemy as sa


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


def lock_runs_shared(conn: Any, run_ids: list[str]) -> None:
    conn.execute(
        sa.text("SELECT id FROM workflow_runs WHERE id = ANY(CAST(:ids AS VARCHAR[])) ORDER BY id FOR SHARE"),
        {"ids": run_ids},
    ).all()
    conn.execute(
        sa.text(
            "SELECT artifact_id FROM workflows WHERE artifact_id IN (SELECT artifact_id FROM workflow_runs "
            "WHERE id = ANY(CAST(:ids AS VARCHAR[]))) ORDER BY artifact_id FOR SHARE"
        ),
        {"ids": run_ids},
    ).all()


def lock_run_chain_shared(conn: Any, run_id: str) -> list[str]:
    ids = run_chain_ids(conn, run_id)
    lock_runs_shared(conn, ids)
    return ids
