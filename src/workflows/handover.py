from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from src.workflows import rights
from src.workflows.errors import NotEligible, OwnerFixed, OwnerNotPerson, WorkflowError

logger = logging.getLogger(__name__)

AUDITED_EFFECTS = ("authority_epoch", "approvals_voided", "tasks_voided", "consents_lapsed", "deputies_removed")


def hand_over(*, user_id: str, artifact_id: str, new_owner_user_id: str) -> dict[str, Any]:
    from src.artifacts.ownership import transfer_ownership
    from src.repositories import artifacts_repo, workflows_repo

    def precheck() -> None:
        from src.workflows import exposure

        workflow = workflows_repo().get(artifact_id)
        if workflow is None:
            raise WorkflowError("no such workflow")
        if exposure.is_instance_owner(workflow["owner_user_id"]):
            raise OwnerFixed("a service workflow stays owned by Agnes, and no workflow is handed to Agnes")
        if workflow["owner_user_id"] != user_id:
            raise NotEligible("only the workflow's owner hands it over")
        if exposure.is_instance_owner(new_owner_user_id):
            raise OwnerFixed("a service workflow stays owned by Agnes, and no workflow is handed to Agnes")
        if new_owner_user_id == user_id:
            raise WorkflowError("the workflow already belongs to you")
        from src.repositories import users_repo
        from src.service_accounts import is_person

        new_owner = users_repo().get_by_id(new_owner_user_id)
        if new_owner is not None and not is_person(new_owner):
            raise OwnerNotPerson("a workflow is owned by a person, not a service account or system identity")
        if new_owner is None or not rights.user_is_active(new_owner_user_id):
            raise WorkflowError("the new owner has to be an active person, named by email or user id")

    def check(pub: dict[str, Any]) -> None:
        if pub.get("owner_user_id") != user_id:
            raise NotEligible("only the workflow's owner hands it over")

    outcome = dict(
        transfer_ownership(
            artifacts_repo(),
            artifact_id,
            new_owner_user_id,
            precheck=precheck,
            check=check,
            expected_workflow_owner=user_id,
        ).handover
    )
    _notify(new_owner_user_id, user_id, artifact_id, outcome.get("authority_epoch"))
    return {
        "artifact_id": artifact_id,
        "new_owner_user_id": new_owner_user_id,
        "paused_reason": (workflows_repo().get(artifact_id) or {}).get("paused_reason"),
        **outcome,
    }


def audit(*, actor_user_id: str, artifact_id: str, new_owner_user_id: str, outcome: dict[str, Any], by: str) -> None:
    if not outcome:
        return
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_user_id,
        action="workflow.handover",
        resource=artifact_id,
        params={
            "new_owner_user_id": new_owner_user_id,
            "by": by,
            **{key: outcome[key] for key in AUDITED_EFFECTS if key in outcome},
        },
    )


def _notify(new_owner: str, previous: str, artifact_id: str, epoch: int | None) -> None:
    from src.workflows.notify import deliver

    deliver(
        new_owner,
        {
            "kind": "workflow_handover",
            "title": "A workflow was handed to you",
            "body": "It is paused. Check it, ask for the consents it needs, then resume and activate it.",
            "event_key": f"workflow-handover:{artifact_id}:{previous}:{epoch}",
            "url": f"/workflows/{quote(artifact_id, safe='')}",
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )
