from __future__ import annotations

from sqlalchemy.engine import Connection

from src.artifacts.errors import InvalidState


def refuse_delete_of_pinned_version(artifact_id: str, number: int) -> None:
    from src.repositories import workflows_repo

    if workflows_repo().version_pinned(artifact_id, number):
        raise InvalidState(
            f"v{number} is pinned by a workflow activation",
            hint="activate another version first; a version that was ever activated is kept as evidence",
        )


def refuse_purge_of_activated_workflow(artifact_id: str) -> None:
    from src.repositories import workflows_repo

    if workflows_repo().has_activations(artifact_id):
        raise InvalidState(
            "this workflow was activated; its definition is kept as evidence of what ran",
            hint="leave it in the bin",
        )


def pause_on_trash(artifact_id: str) -> None:
    from src.repositories import workflows_repo

    workflows_repo().pause(artifact_id, "trashed")


def handover_in(conn: Connection, artifact_id: str, new_owner_user_id: str) -> None:
    from src.repositories import workflows_repo

    workflows_repo().handover_in(conn, artifact_id, new_owner_user_id)
