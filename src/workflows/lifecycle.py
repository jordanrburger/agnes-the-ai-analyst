from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Connection

from src.artifacts.errors import InvalidState


def _repo() -> Any:
    from src.repositories import RequiresPostgresBackend, use_pg, workflows_repo

    if not use_pg():
        return None
    try:
        return workflows_repo()
    except RequiresPostgresBackend:
        return None


def refuse_delete_of_pinned_version(artifact_id: str, number: int) -> None:
    repo = _repo()
    if repo is not None and repo.version_pinned(artifact_id, number):
        raise InvalidState(
            f"v{number} is pinned by a workflow activation or a test run",
            hint="a version that was ever activated or test-run is kept as evidence of what ran",
        )


def refuse_purge_of_activated_workflow(artifact_id: str) -> None:
    repo = _repo()
    if repo is not None and repo.has_activations(artifact_id):
        raise InvalidState(
            "this workflow was activated or test-run; its definition is kept as evidence of what ran",
            hint="leave it in the bin",
        )


def refuse_generic_publish(artifact_id: str) -> None:
    repo = _repo()
    if repo is not None and repo.is_workflow(artifact_id):
        raise InvalidState(
            "this artifact is a workflow; its versions are saved with the workflow API",
            hint="use agnes workflow update, so the definition is validated",
        )


def pause_on_trash(artifact_id: str) -> None:
    repo = _repo()
    if repo is not None:
        repo.pause(artifact_id, "trashed")


def pause_on_trash_in(conn: Connection, artifact_id: str) -> None:
    repo = _repo()
    if repo is not None:
        repo.pause_in(conn, artifact_id, "trashed")


def handover_in(
    conn: Connection, artifact_id: str, new_owner_user_id: str, expected_owner: str | None = None
) -> dict[str, int]:
    repo = _repo()
    if repo is None or not repo.is_workflow(artifact_id):
        return {}
    from src.repositories import workflow_authority_repo

    _refuse_instance_owner_change(conn, artifact_id, new_owner_user_id)
    authority = workflow_authority_repo()
    roots = authority.lock_approval_roots_in(conn, artifact_id)
    epoch = repo.handover_in(conn, artifact_id, new_owner_user_id, expected_owner)
    if not epoch:
        return {}
    from src.repositories.workflow_event_webhooks_pg import drop_for_handover_in

    drop_for_handover_in(conn, artifact_id)
    from src.repositories.workflow_triggers_pg import drop_for_handover_in as drop_trigger_in

    drop_trigger_in(conn, artifact_id)
    result = {
        "authority_epoch": epoch,
        "approvals_voided": authority.void_open_approvals_in(conn, artifact_id, roots),
        "tasks_voided": authority.void_open_tasks_in(conn, artifact_id, roots),
        "consents_lapsed": authority.lapse_consents_in(conn, artifact_id),
        "deputies_removed": authority.clear_deputies_in(conn, artifact_id),
    }
    from src.workflows.engine.jobs import kick_run

    for root in roots:
        kick_run(root)
    return result


def _refuse_instance_owner_change(conn: Connection, artifact_id: str, new_owner_user_id: str) -> None:
    import sqlalchemy as sa
    from fastapi import HTTPException

    from src.service_accounts import is_person
    from src.workflows import exposure

    current = conn.execute(
        sa.text("SELECT owner_user_id FROM workflows WHERE artifact_id = :id"), {"id": artifact_id}
    ).scalar()
    if exposure.is_instance_owner(current) or exposure.is_instance_owner(new_owner_user_id):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "instance_workflow_owner_fixed",
                "message": "a service workflow stays owned by Agnes; create a new workflow instead",
            },
        )
    new_owner = (
        conn.execute(sa.text("SELECT * FROM users WHERE id = :id"), {"id": new_owner_user_id}).mappings().first()
    )
    if new_owner is None or not is_person(dict(new_owner)):
        raise HTTPException(
            status_code=409,
            detail={"error": "workflow_owner_not_person", "message": "a workflow is owned by a person"},
        )
