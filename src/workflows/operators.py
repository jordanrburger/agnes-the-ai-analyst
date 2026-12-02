from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

from src.workflows import rights
from src.workflows.errors import NotEligible, WorkflowError

logger = logging.getLogger(__name__)

DEPUTY_OPERATIONS = (
    "view",
    "pause",
    "resume",
    "rerun_failed",
    "resolve_outcome_unknown",
    "answer_approval",
)
INSTANCE_ADMIN_OPERATIONS = (
    "view",
    "activate",
    "deactivate",
    "pause",
    "resume",
    "start_run",
    "test_run",
    "save_version",
    "rerun_failed",
    "grant_job",
    "resolve_outcome_unknown",
)
STOP_OPERATIONS = ("pause", "deactivate")
DEPUTY_RESUMABLE_PAUSES = ("owner_request", "failure_threshold")
MAX_DEPUTY_DAYS = 366


class InvalidDeputy(WorkflowError):
    code = "invalid_deputy"


@dataclass(frozen=True)
class Operator:
    user_id: str
    artifact_id: str
    owner_user_id: str
    role: Literal["owner", "deputy", "instance_admin"]

    @property
    def acting_as_deputy(self) -> bool:
        return self.role == "deputy"

    @property
    def has_owner_authority(self) -> bool:
        return self.role in ("owner", "instance_admin")


def instance_operations_for(principal: Any) -> list[str]:
    from src.workflows import exposure

    if exposure.is_instance_admin(principal):
        return [operation for operation in INSTANCE_ADMIN_OPERATIONS if operation != "view"]
    if exposure.is_instance_admin(principal, stopping=True):
        return list(STOP_OPERATIONS)
    return []


def resolve_operator(
    user_id: str, artifact_id: str, operation: str, now: datetime | None = None, *, principal: Any = None
) -> Operator:
    from src.repositories import workflow_authority_repo, workflows_repo
    from src.workflows import exposure

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    owner = workflow["owner_user_id"]
    if exposure.is_instance_workflow(workflow):
        stopping = operation in STOP_OPERATIONS
        if operation in INSTANCE_ADMIN_OPERATIONS and exposure.is_instance_admin(principal, stopping=stopping):
            return Operator(user_id, artifact_id, owner, "instance_admin")
        raise NotEligible("only an admin operates a service workflow")
    if owner is not None and user_id == owner:
        return Operator(user_id, artifact_id, owner, "owner")
    if operation not in DEPUTY_OPERATIONS:
        raise NotEligible("only the workflow's owner can do this")
    clock = now or datetime.now(UTC)
    if owner is None or not workflow_authority_repo().is_active_deputy(artifact_id, user_id, clock):
        raise NotEligible("only the workflow's owner or an active deputy can do this")
    return Operator(user_id, artifact_id, owner, "deputy")


def notify_deputy_action(operator: Operator, event_id: str | None, action: str) -> bool:
    if not operator.acting_as_deputy or event_id is None:
        return False
    from src.repositories import workflow_authority_repo
    from src.workflows.notify import deliver, workflow_title
    from src.workflows.readiness import person_name

    title = workflow_title(operator.artifact_id)
    delivered = deliver(
        operator.owner_user_id,
        {
            "kind": "workflow_deputy_action",
            "title": f"A deputy acted on {title}" if title else "A deputy acted on your workflow",
            "body": f"{person_name(operator.user_id)} {action}.",
            "event_key": f"workflow-deputy:{event_id}",
            "url": f"/workflows/{quote(operator.artifact_id, safe='')}",
            "target_type": "artifact",
            "target_id": operator.artifact_id,
        },
    )
    if delivered:
        workflow_authority_repo().mark_owner_notified(event_id)
    else:
        logger.warning("the owner was not told about deputy event %s", event_id)
    return delivered


def pause(*, user_id: str, artifact_id: str, principal: Any = None) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo

    operator = resolve_operator(user_id, artifact_id, "pause", principal=principal)
    result = workflow_authority_repo().pause_workflow(
        artifact_id, "owner_request", actor_user_id=user_id, instance_admin=operator.role == "instance_admin"
    )
    _wake_runs(artifact_id)
    notify_deputy_action(
        Operator(user_id, artifact_id, operator.owner_user_id, result["role"]),
        result["event_id"],
        "paused the workflow",
    )
    return {
        "paused": True,
        "changed": result["changed"],
        "paused_reason": result["paused_reason"],
        "by": result["role"],
    }


def resume(*, user_id: str, artifact_id: str, principal: Any = None) -> dict[str, Any]:
    from src.models.workflows import PAUSE_REASONS
    from src.repositories import workflow_authority_repo

    operator = resolve_operator(user_id, artifact_id, "resume", principal=principal)
    result = workflow_authority_repo().resume_workflow(
        artifact_id,
        actor_user_id=user_id,
        instance_admin=operator.role == "instance_admin",
        owner_reasons=tuple(PAUSE_REASONS),
        deputy_reasons=DEPUTY_RESUMABLE_PAUSES,
    )
    _wake_runs(artifact_id)
    notify_deputy_action(
        Operator(user_id, artifact_id, operator.owner_user_id, result["role"]),
        result["event_id"],
        "resumed the workflow",
    )
    return {"paused": False, "changed": result["changed"], "by": result["role"]}


def _wake_runs(artifact_id: str) -> None:
    from src.workflows.engine.jobs import wake_open_runs

    try:
        wake_open_runs(artifact_id)
    except Exception:
        logger.warning("workflow %s: its open runs were not woken; they notice at their next check", artifact_id)


def pausing_deputy(artifact_id: str, paused_at: datetime) -> str | None:
    from src.repositories import workflow_authority_repo

    for event in workflow_authority_repo().deputy_events(artifact_id, 20):
        if event["action"] == "pause" and (event.get("detail") or {}).get("changed") and event["at"] == paused_at:
            return str(event["deputy_user_id"])
    return None


def set_deputy(
    *, owner_user_id: str, artifact_id: str, deputy_user_id: str, ends_at: datetime | None
) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo, workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if workflow["owner_user_id"] != owner_user_id:
        raise NotEligible("only the workflow's owner names deputies")
    if ends_at is None:
        raise InvalidDeputy("a deputy needs an end date")
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    if ends_at <= now:
        raise InvalidDeputy("the end date has to be in the future")
    if ends_at > now + timedelta(days=MAX_DEPUTY_DAYS):
        raise InvalidDeputy(f"a deputy can be named for at most {MAX_DEPUTY_DAYS} days at a time")
    if deputy_user_id == owner_user_id:
        raise InvalidDeputy("the owner does not need to be their own deputy")
    if not rights.user_is_active(deputy_user_id):
        raise InvalidDeputy("the deputy has to be an active person, named by email or user id")
    row = workflow_authority_repo().set_deputy(artifact_id, deputy_user_id, owner_user_id, ends_at)
    _tell_deputy(
        deputy_user_id,
        artifact_id,
        f"You are a deputy for a workflow until {ends_at.date().isoformat()}",
        str(row["granted_at"]),
    )
    return row


def remove_deputy(*, owner_user_id: str, artifact_id: str, deputy_user_id: str) -> bool:
    from src.repositories import workflow_authority_repo, workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if workflow["owner_user_id"] != owner_user_id:
        raise NotEligible("only the workflow's owner removes deputies")
    return workflow_authority_repo().remove_deputy(artifact_id, deputy_user_id, owner_user_id)


def list_deputies(*, user_id: str, artifact_id: str, events_limit: int = 50) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo

    resolve_operator(user_id, artifact_id, "view")
    repo = workflow_authority_repo()
    now = datetime.now(UTC)
    return {
        "deputies": repo.active_deputies(artifact_id, now),
        "events": repo.deputy_events(artifact_id, events_limit),
    }


def _tell_deputy(user_id: str, artifact_id: str, body: str, granted_at: str) -> None:
    from src.workflows.notify import deliver

    deliver(
        user_id,
        {
            "kind": "workflow_deputy_named",
            "title": "You were named a deputy",
            "body": body,
            "event_key": f"workflow-deputy-named:{artifact_id}:{user_id}:{granted_at}",
            "url": f"/workflows/{quote(artifact_id, safe='')}",
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )
