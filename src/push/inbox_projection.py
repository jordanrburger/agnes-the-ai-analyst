from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.inbox_roll_up import asks_person
from src.push.inbox_phrases import NEEDS_YOU_BODY, UPDATE_BODY, phrase_for
from src.push.text import clip

logger = logging.getLogger(__name__)

NAME_MAX = 80
ACCESS_BOUND_KINDS = frozenset(
    {
        "artifact_share",
        "artifact_mention",
        "artifact_expiry",
        "artifact_access_end",
        "artifact_data_approval",
        "artifact_data_approval_revoked",
        "artifact_public_link_admin_off",
        "artifact_code_review",
        "report_action_outcome",
        "artifact_row_cap",
        "workflow_task",
        "workflow_message",
        "workflow_approval",
        "workflow_consent_request",
        "agent_shared_with_you",
    }
)


class TargetRefused(Exception):
    pass


@dataclass(frozen=True)
class InboxProjection:
    title: str
    subtitle: str
    body: str
    area: str
    needs_you: bool


def _clean(value: Any) -> str:
    return clip(str(value or ""), NAME_MAX)


def _artifact_title(user: dict[str, Any], artifact_id: str) -> str:
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or artifact.get("status") == "trashed" or effective_level(user, artifact) is None:
        raise TargetRefused("artifact")
    return _clean(artifact.get("title"))


def _workflow_title(artifact_id: Any) -> str:
    from src.repositories import artifacts_repo

    if not artifact_id:
        return ""
    artifact = artifacts_repo().get(str(artifact_id))
    if artifact is None or artifact.get("status") == "trashed":
        raise TargetRefused("workflow")
    return _clean(artifact.get("title"))


def _task_title(user: dict[str, Any], task_id: str) -> str:
    from src.repositories import workflow_human_tasks_repo
    from src.repositories.workflow_human_tasks_pg import may_view

    repo = workflow_human_tasks_repo()
    task = repo.get(task_id)
    if (
        task is None
        or not may_view(task, user["id"])
        or task["state"] not in ("open", "delivered")
        or (task["state"] == "open" and task["expires_at"] <= datetime.now(UTC))
    ):
        raise TargetRefused("workflow_task")
    return _workflow_title((repo.context_for(task_id) or {}).get("artifact_id"))


def _approval_title(user: dict[str, Any], approval_id: str) -> str:
    from src.repositories import workflow_approvals_repo
    from src.workflows.approvals import effective_state, visible_to

    repo = workflow_approvals_repo()
    approval = repo.get(approval_id)
    if approval is None:
        raise TargetRefused("workflow_approval")
    context = repo.context_for([approval_id]).get(approval_id)
    now = datetime.now(UTC)
    if not visible_to(approval, context, str(user["id"]), now) or effective_state(approval, now) != "pending":
        raise TargetRefused("workflow_approval")
    return _workflow_title((context or {}).get("artifact_id"))


def _consent_title(user: dict[str, Any], artifact_id: str) -> str:
    from src.workflows.consents import consent_request

    request = consent_request(artifact_id, str(user["id"]))
    if request is None:
        raise TargetRefused("workflow_consent_request")
    return _clean(request.get("workflow_title"))


_TITLES = {
    "artifact": _artifact_title,
    "workflow_task": _task_title,
    "workflow_approval": _approval_title,
    "workflow_consent_request": _consent_title,
}


def _target_agent_id(target_type: str, target_id: str) -> str | None:
    from src.repositories import agent_questions_repo, agent_tasks_repo

    if target_type == "agent":
        return target_id
    if target_type == "agent_task":
        row = agent_tasks_repo().get(target_id)
    elif target_type == "agent_question":
        row = agent_questions_repo().get(target_id)
    else:
        return None
    return str(row["agent_id"]) if row and row.get("agent_id") else None


def _agent_name(user_id: str, target_type: str, target_id: str) -> str:
    from app.chat.agent_display import UNRESOLVED, resolve_agent_display
    from src.agent_runnable import runnable_agent_ids
    from src.repositories import agents_repo

    agent_id = _target_agent_id(target_type, target_id)
    if not agent_id:
        return ""
    if agent_id not in runnable_agent_ids(user_id, {agent_id: agents_repo().get_by_id(agent_id)}):
        raise TargetRefused("agent")
    display = resolve_agent_display(user_id, [agent_id]).get(agent_id)
    if display is None or display is UNRESOLVED or display.is_default or display.deleted:
        return ""
    return _clean(display.name)


def project(row: dict[str, Any], user: dict[str, Any]) -> InboxProjection | None:
    from app.notifications import NEEDS_YOU_KINDS

    kind = str(row["kind"])
    target_type = str(row.get("target_type") or "")
    target_id = str(row.get("target_id") or "")
    phrase = phrase_for(kind)
    asks = asks_person(row, NEEDS_YOU_KINDS)
    title, body = phrase.area, ""
    try:
        if target_id and target_type in _TITLES:
            body = _TITLES[target_type](user, target_id)
        if target_id:
            title = _agent_name(str(user["id"]), target_type, target_id) or phrase.area
    except TargetRefused:
        if kind in ACCESS_BOUND_KINDS:
            return None
    except Exception:
        logger.warning("inbox push target lookup failed for notification %s", row.get("id"), exc_info=True)
    return InboxProjection(
        title=title,
        subtitle=phrase.subtitle,
        body=body or (NEEDS_YOU_BODY if asks else UPDATE_BODY),
        area=phrase.area,
        needs_you=asks,
    )
