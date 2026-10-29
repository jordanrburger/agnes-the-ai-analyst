from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.api.agent_schedules import (
    MAX_SCHEDULES_PER_AGENT,
    ScheduleOut,
    _serialize,
    _validate_timezone,
    validate_schedule_terms,
)
from app.api.agent_topics import require_posting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import require_human_credential, require_session_token
from src.audit_helpers import log_safe
from src.human_turn import HumanTurnRefused, verified_human_turn
from src.repositories import (
    agent_schedule_proposals_repo,
    agent_schedules_repo,
    agents_repo,
    chat_session_repo,
    users_repo,
)
from src.repositories.agent_schedule_proposals_pg import ProposalRefusal
from src.scheduler import describe_schedule, next_due_at

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-schedule-proposals"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

PROPOSAL_TTL = timedelta(hours=24)
MAX_PENDING_PER_AGENT = 5
NEXT_RUNS_SHOWN = 3
WEB_SURFACES = frozenset({"web"})

_MESSAGES = {
    "not_your_agent": "Only the owner of an agent can ask it to propose a schedule, in their own chat with it.",
    "human_turn_required": (
        "A schedule can be proposed only while the owner is typing to the agent in a web chat, "
        "not from a scheduled, triggered, delegated or API run."
    ),
    "agent_not_found": "This agent is not available.",
    "default_agent": "A default agent cannot have schedules.",
    "agent_is_draft": "This agent is still a draft. Mark it ready first, then ask again.",
    "agent_paused": "This agent is paused. Resume it first, then ask again.",
    "too_many_pending_proposals": (
        f"There are already {MAX_PENDING_PER_AGENT} schedule proposals waiting for the owner. "
        "Ask them to confirm or decline those first."
    ),
    "proposal_not_found": "Schedule proposal not found.",
    "proposal_expired": "This proposal has expired. Ask the agent to propose the schedule again.",
    "proposal_declined": "This proposal was declined.",
    "proposal_already_created": "This proposal was already confirmed; its schedule exists.",
    "schedule_limit": f"The agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules.",
    "schedule_name_taken": "A schedule with this name already exists for this agent. Decline this one and ask again with another name.",
    "timezone_lookup_failed": "The owner's time zone could not be read. Try again in a moment.",
}


def _err(status: int, code: str, message: str | None = None) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message or _MESSAGES.get(code, code)})


def _refusal(exc: ProposalRefusal) -> HTTPException:
    return _err(exc.status, exc.code)


class ProposeScheduleRequest(BaseModel):
    name: str
    schedule: str
    prompt: str
    timezone: str | None = None


class ScheduleProposalOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str | None = None
    agent_slug: str | None = None
    name: str
    schedule: str
    schedule_label: str | None = None
    timezone: str
    prompt: str
    status: str
    schedule_id: str | None = None
    session_id: str | None = None
    created_at: str
    expires_at: str
    decided_at: str | None = None
    next_runs: list[str] = []
    confirm_url: str | None = None


class ConfirmScheduleProposalOut(BaseModel):
    proposal: ScheduleProposalOut
    schedule: ScheduleOut | None = None
    created: bool


def confirm_link(proposal_id: str) -> str:
    from app.auth.public_url import pinned_public_base_url, shareable_origin

    path = f"/agents/schedule-proposals/{proposal_id}"
    origin = shareable_origin() or pinned_public_base_url()
    return f"{origin.rstrip('/')}{path}" if origin else path


def _next_runs(row: dict[str, Any]) -> list[datetime]:
    if row["status"] != "pending":
        return []
    cursor = datetime.now(UTC)
    runs: list[datetime] = []
    for _ in range(NEXT_RUNS_SHOWN):
        following = next_due_at(row["schedule"], cursor.isoformat(), now=cursor, tz=row["timezone"])
        if following is None:
            break
        runs.append(following.astimezone(UTC))
        cursor = following
    return runs


def _view(row: dict[str, Any]) -> dict[str, Any]:
    upcoming = _next_runs(row)
    agent = agents_repo().get_by_id(row["agent_id"]) or {}
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "agent_name": agent.get("name"),
        "agent_slug": agent.get("slug"),
        "name": row["name"],
        "schedule": row["schedule"],
        "schedule_label": describe_schedule(row["schedule"], row["timezone"]),
        "timezone": row["timezone"],
        "prompt": row["prompt"],
        "status": row["status"],
        "schedule_id": row["schedule_id"],
        "session_id": row.get("session_id"),
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat(),
        "decided_at": row["decided_at"].isoformat() if row["decided_at"] else None,
        "next_runs": [moment.isoformat() for moment in upcoming],
        "confirm_url": confirm_link(row["id"]) if row["status"] == "pending" else None,
    }


def _resolve_timezone(explicit: str | None, owner_user_id: str) -> str:
    from src.personal_agent.settings import instance_timezone, user_timezone

    if explicit is not None and explicit.strip():
        return str(_validate_timezone(explicit))
    try:
        own = user_timezone(owner_user_id)
    except SQLAlchemyError:
        raise _err(503, "timezone_lookup_failed") from None
    return own or instance_timezone()


def _audit(action: str, owner_id: str, proposal: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
    log_safe(
        user_id=owner_id,
        action=action,
        resource=f"agent_schedule_proposal:{proposal['id']}",
        params={
            "agent_id": proposal["agent_id"],
            "session_id": proposal["session_id"],
            "proposal_id": proposal["id"],
            "timezone": proposal["timezone"],
            **(extra or {}),
        },
        result="success",
        client_kind="agent",
    )


@router.post("/agent-schedule-proposals", response_model=ScheduleProposalOut, status_code=201)
def propose_schedule(
    body: ProposeScheduleRequest,
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict:
    """Record a recurring run the agent proposes for its owner, from inside the owner's live web chat. Nothing is scheduled: the proposal is inert until the owner opens `confirm_url` in a browser and presses Create schedule. The agent and the owner come from the session, never from the body. The time zone is the one given, else the owner's, else the instance default, and is frozen into the proposal. `403 not_your_agent` for anyone but the agent's owner, `403 human_turn_required` for a scheduled, triggered, delegated, API or channel run, `409 agent_is_draft` / `agent_paused` / `default_agent`, `429 too_many_pending_proposals`."""
    session_id, caller_user_id, _email = principal
    repo = agent_schedule_proposals_repo()
    owner = users_repo().get_by_id(caller_user_id)
    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if owner is None or agent is None or agent.get("deleted_at") is not None:
        raise _err(403, "not_your_agent")
    if str(agent.get("owner_user_id")) != str(caller_user_id):
        raise _err(403, "not_your_agent")
    try:
        verified_human_turn(owner, session_id, agent_id, WEB_SURFACES)
    except HumanTurnRefused as exc:
        raise _err(403, exc.code) from exc
    blocked = repo.agent_block_reason(agent_id, str(caller_user_id))
    if blocked is not None:
        raise _err(404 if blocked == "agent_not_found" else 409, blocked)
    terms = validate_schedule_terms(body.name, body.schedule, body.prompt, None)
    timezone = _resolve_timezone(body.timezone, str(caller_user_id))
    try:
        row = repo.create(
            id=str(uuid.uuid4()),
            agent_id=agent_id,
            owner_user_id=str(caller_user_id),
            session_id=session_id,
            name=terms["name"],
            schedule=terms["schedule"],
            timezone=timezone,
            prompt=terms["prompt"],
            expires_at=datetime.now(UTC) + PROPOSAL_TTL,
            max_pending=MAX_PENDING_PER_AGENT,
        )
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    _audit("agent_schedule_proposals.create", str(caller_user_id), row, {"name": row["name"]})
    return _view(row)


def owned_proposal(proposal_id: str, user_id: str) -> dict[str, Any] | None:
    row = agent_schedule_proposals_repo().get(proposal_id)
    if row is None or str(row["owner_user_id"]) != str(user_id):
        return None
    agent = agents_repo().get_by_id(str(row["agent_id"]))
    if agent is None or agent.get("deleted_at") is not None or str(agent.get("owner_user_id")) != str(user_id):
        return None
    return row


def _owned(proposal_id: str, user: dict) -> dict[str, Any]:
    row = owned_proposal(proposal_id, str(user["id"]))
    if row is None:
        raise _err(404, "proposal_not_found")
    return row


@router.get("/schedule-proposals/{proposal_id}", response_model=ScheduleProposalOut)
def get_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """One schedule proposal an agent made for the caller, with its exact terms, the next run times in its time zone and its state (`pending`, `created`, `declined` or `expired`). Anyone but the owner gets `404 proposal_not_found`."""
    return _view(_owned(proposal_id, user))


@router.post(
    "/schedule-proposals/{proposal_id}/confirm",
    response_model=ConfirmScheduleProposalOut,
    dependencies=[Depends(require_session_token)],
)
def confirm_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Create the schedule a proposal describes, running unattended as the caller. Only the owner's own browser session can do this: a chat or agent sandbox credential, a personal access token and an MCP connector token are all refused. Confirming twice returns the same schedule without creating another. `409 proposal_expired` / `proposal_declined` / `schedule_name_taken`, `400 schedule_limit`."""
    _owned(proposal_id, user)
    try:
        row, created = agent_schedule_proposals_repo().confirm(
            proposal_id, str(user["id"]), MAX_SCHEDULES_PER_AGENT, str(uuid.uuid4())
        )
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    schedule = agent_schedules_repo().get(row["schedule_id"]) if row["schedule_id"] else None
    if created:
        _audit(
            "agent_schedules.create",
            str(user["id"]),
            row,
            {
                "created_via": "agent_proposal",
                "confirmed_by_user_id": str(user["id"]),
                "schedule_id": row["schedule_id"],
                "name": row["name"],
            },
        )
    return {"proposal": _view(row), "schedule": _serialize(schedule) if schedule else None, "created": created}


@router.post(
    "/schedule-proposals/{proposal_id}/decline",
    response_model=ScheduleProposalOut,
    dependencies=[Depends(require_session_token)],
)
def decline_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Decline a schedule proposal; nothing is scheduled. Only the owner's own browser session can do this. Declining twice is harmless; `409 proposal_already_created` once the schedule exists."""
    _owned(proposal_id, user)
    try:
        row = agent_schedule_proposals_repo().decline(proposal_id, str(user["id"]))
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    _audit("agent_schedule_proposals.decline", str(user["id"]), row)
    return _view(row)
