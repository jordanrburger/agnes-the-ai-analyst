from __future__ import annotations

import logging
from typing import Any

from src.workflows import rights
from src.workflows.errors import NotEligible, WorkflowError

logger = logging.getLogger(__name__)


def hand_over(*, user_id: str, artifact_id: str, new_owner_user_id: str) -> dict[str, Any]:
    from app.api.artifacts_admin import transfer_ownership_locked
    from src.repositories import artifacts_repo, workflows_repo

    if new_owner_user_id == user_id:
        raise WorkflowError("the workflow already belongs to you")

    def precheck() -> None:
        workflow = workflows_repo().get(artifact_id)
        if workflow is None:
            raise WorkflowError("no such workflow")
        if workflow["owner_user_id"] != user_id:
            raise NotEligible("only the workflow's owner hands it over")
        if not rights.user_is_active(new_owner_user_id):
            raise WorkflowError("the new owner has to be an active person")

    def check(pub: dict[str, Any]) -> None:
        if pub.get("owner_user_id") != user_id:
            raise NotEligible("only the workflow's owner hands it over")

    outcome = transfer_ownership_locked(
        artifacts_repo(),
        artifact_id,
        new_owner_user_id,
        precheck=precheck,
        check=check,
        expected_workflow_owner=user_id,
    )
    _notify(new_owner_user_id, user_id, artifact_id)
    return {
        "artifact_id": artifact_id,
        "new_owner_user_id": new_owner_user_id,
        "paused_reason": (workflows_repo().get(artifact_id) or {}).get("paused_reason"),
        **outcome,
    }


def _notify(new_owner: str, previous: str, artifact_id: str) -> None:
    from src.repositories import workflows_repo
    from src.workflows.notify import deliver

    epoch = (workflows_repo().get(artifact_id) or {}).get("authority_epoch")
    deliver(
        new_owner,
        {
            "kind": "workflow_handover",
            "title": "A workflow was handed to you",
            "body": "It is paused. Check it, ask for the consents it needs, then resume and activate it.",
            "event_key": f"workflow-handover:{artifact_id}:{previous}:{epoch}",
            "url": f"/artifacts/{artifact_id}",
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )
