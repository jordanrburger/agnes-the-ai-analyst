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


def chain_gates(conn: Any, run_ids: list[str]) -> list[dict[str, Any]]:
    rows = conn.execute(
        sa.text(
            "SELECT r.id, r.state AS run_state, r.mode, r.authority_epoch AS run_epoch, "
            "r.cancel_requested_at, w.authority_epoch AS current_epoch, w.paused_at, "
            "a.state AS activation_state, a.authority_epoch AS activation_epoch "
            "FROM workflow_runs r JOIN workflows w ON w.artifact_id = r.artifact_id "
            "JOIN workflow_activations a ON a.id = r.activation_id "
            "WHERE r.id = ANY(CAST(:ids AS VARCHAR[]))"
        ),
        {"ids": run_ids},
    ).mappings()
    return [dict(r) for r in rows]


def activation_runs(activation_state: str | None, mode: str | None) -> bool:
    return activation_state == "active" or (activation_state == "test" and mode == "test")


def chain_problem(gates: list[dict[str, Any]]) -> str | None:
    if any(g["cancel_requested_at"] is not None or g["run_state"] == "cancelled" for g in gates):
        return "cancel"
    if any(g["paused_at"] is not None for g in gates):
        return "paused"
    if any(
        g["current_epoch"] != g["run_epoch"]
        or g["activation_epoch"] != g["run_epoch"]
        or not activation_runs(g["activation_state"], g["mode"])
        for g in gates
    ):
        return "authority"
    return None


def activation_replaced(gates: list[dict[str, Any]]) -> bool:
    current = all(g["current_epoch"] == g["run_epoch"] and g["activation_epoch"] == g["run_epoch"] for g in gates)
    return current and any(not activation_runs(g["activation_state"], g["mode"]) for g in gates)
