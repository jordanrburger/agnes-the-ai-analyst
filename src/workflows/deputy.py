from __future__ import annotations

from typing import Any


def record_deputy_operation(
    *,
    artifact_id: str,
    deputy_user_id: str,
    action: str,
    run_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> str:
    from app.notifications import publish_notification
    from src.repositories import workflow_authority_repo, workflows_repo

    authority = workflow_authority_repo()
    event_id = authority.record_deputy_event(
        artifact_id=artifact_id,
        deputy_user_id=deputy_user_id,
        action=action,
        run_id=run_id,
        detail=detail or {},
    )
    workflow = workflows_repo().get(artifact_id)
    owner = workflow["owner_user_id"] if workflow else None
    if owner:
        publish_notification(
            owner,
            {
                "kind": "workflow_deputy_action",
                "title": "A deputy acted on your workflow",
                "body": f"{action}",
                "event_key": f"workflow-deputy:{event_id}",
                "url": f"/artifacts/{artifact_id}",
                "target_type": "artifact",
                "target_id": artifact_id,
            },
        )
        authority.mark_owner_notified(event_id)
    return event_id
