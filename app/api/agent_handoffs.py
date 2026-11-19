from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.agent_exchanges import require_asking_principal
from app.api.agent_topics import require_posting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.agent_surface_parity import require_person_credential_for_agents
from app.auth.dependencies import require_human_credential
from src.agent_handoffs import service, settings
from src.agent_tasks.commands import TaskRefusal
from src.request_memo import request_memo_scope


def require_agent_handoffs_enabled() -> None:
    if not settings.enabled():
        raise HTTPException(status_code=404, detail={"code": settings.DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1",
    tags=["agent-handoffs"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_agent_handoffs_enabled)],
)


def _refuse(exc: TaskRefusal) -> HTTPException:
    detail: dict[str, Any] = {"code": exc.code}
    if isinstance(exc, service.HandoffAgentNotFound):
        detail["candidates"] = exc.candidates
    if isinstance(exc, service.HandoffNeedsPermission):
        detail.update(exc.result)
    return HTTPException(status_code=exc.status, detail=detail)


class HandoffBody(BaseModel):
    agent: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=8000)
    context: str = Field(default="", max_length=8000)


class HandoffOut(BaseModel):
    status: Literal["handed_off", "needs_permission"]
    handoff_id: str
    agent: str
    session_id: str
    waiting: bool
    message: str


class HandoffView(BaseModel):
    id: str
    from_agent: str
    to_agent: str
    origin: Literal["chat", "channel", "unattended"]
    goal: str
    status: Literal["queued", "working", "retrying", "done", "failed", "waiting_for_permission", "denied"]
    status_text: str
    result: str | None = None
    session_id: str | None = None
    created_at: str | None = None
    finished_at: str | None = None


class HandoffListOut(BaseModel):
    data: list[HandoffView]


@router.post("/agent-handoffs", response_model=HandoffOut, status_code=201)
def hand_off(body: HandoffBody, principal: tuple[str, str, str] = Depends(require_posting_session)) -> dict:
    """Hand work to another agent and carry on, from a run of the handing agent. The other agent is another agent of the handing agent's owner; with `agent_handoff_chains` on, the person the run works for must also be able to use it, and the person's own agent may also hand off to an agent someone shared with them. `agent` is the other agent's slug, id or name; `goal` says what to do and what done looks like; `context` is what it needs to know. The other agent works on it in the background as a task, as the owner, and its result is posted into the conversation where it was handed off (the owner's private conversation with the handing agent when that was a channel). From a run that holds a task, or an unattended run, the task waits for the result and continues with it (`waiting: true`): stop the run. An unattended run (scheduled, webhook, API or task) hands off only between two agents the person allowed: without that permission it answers `409 handoff_needs_permission` with the `handoff_id`, `waiting` and a `message`, the person is asked to allow it, and a waiting task continues once they decide; `409 handoff_permission_changed` when the person took the permission back while the handoff started (try again). Only the owner can hand work off: a turn someone else started is refused (`403 handoff_owner_only`). `404 handoff_agent_not_found` (with `candidates`), `403 handoff_agent_not_yours`, `422 handoff_to_self|goal_required|goal_too_long`, `409 handoff_agent_unavailable|handoff_depth_exceeded|handoff_from_answer_run`, `429 handoff_limit_open|handoff_daily_limit|handoff_budget_exhausted`. With `agent_handoff_chains` on: the target may be another agent of the handing agent's own owner that the person may use, or, from the person's own agent, any agent they may use (an agent shared with them included; someone else's shared agent never hands off to the person's agents), handed-off work may be handed on, a first handoff between two agents answers `status: needs_permission` until the person allows it, and `409 handoff_loop|handoff_chain_too_long|handoff_chain_stopped`."""
    session_id, caller_user_id, _email = principal
    try:
        return service.hand_off(
            session_id=session_id,
            caller_user_id=caller_user_id,
            agent_ref=body.agent,
            goal=body.goal,
            context=body.context,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-handoffs", response_model=HandoffListOut)
def list_handoffs(
    limit: int = Query(default=20, ge=1, le=200),
    principal: tuple[str | None, str, str] = Depends(require_asking_principal),
) -> dict:
    """Work handed between one person's agents, newest first, with where each stands (`status`: `queued`, `working`, `retrying`, `done` with the `result`, `failed`, `waiting_for_permission`, `denied`) and the conversation the result goes to. From an agent's run: the handoffs this agent made or got, for its owner only. With a person's own sign-in: all handoffs between their agents."""
    session_id, caller_user_id, _email = principal
    try:
        if session_id:
            return {"data": service.list_for_session(session_id, caller_user_id, limit=limit)}
        return {"data": service.list_for_user(caller_user_id, limit=limit)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


class PermissionDecisionOut(BaseModel):
    handoff_id: str
    state: str
    changed: bool


class ChainAgent(BaseModel):
    id: str
    name: str
    openable: bool


class ChainStep(BaseModel):
    handoff_id: str
    from_agent: str
    to_agent: str
    to_agent_id: str | None = None
    goal: str
    status: str
    created_at: str | None = None
    finished_at: str | None = None


class ChainOut(BaseModel):
    chain_id: str
    agents: list[ChainAgent]
    status: Literal["working", "waiting_for_permission", "done", "failed", "denied", "stopped", "queued"]
    stoppable: bool
    session_id: str | None = None
    steps: list[ChainStep]


class ChainListOut(BaseModel):
    data: list[ChainOut]


@router.post("/agent-handoffs/{handoff_id}/allow", response_model=PermissionDecisionOut)
def allow_handoff(handoff_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Allow, once, an agent to hand work to another agent you use; this handoff starts now and later ones between the same two agents start without asking. Only the person the handoff works for, with their own sign-in; anyone else gets `404 handoff_not_found`. A handoff already decided answers `changed: false`. `409 handoff_agent_unavailable` when you can no longer use the receiving agent. Needs a web session or a full-surface personal token (`agnes agent handoff allow`); a Claude connector, a CLI login token and an agent run cannot allow."""
    try:
        return service.decide_permission(handoff_id, str(user["id"]), allow=True)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-handoffs/{handoff_id}/deny", response_model=PermissionDecisionOut)
def deny_handoff(handoff_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """Refuse a handoff that waits for your permission; nothing is handed over, and an agent task waiting for it continues without it. Only the person the handoff works for; anyone else gets `404 handoff_not_found`. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can."""
    try:
        return service.decide_permission(handoff_id, str(user["id"]), allow=False)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-handoff-chains", response_model=ChainListOut, dependencies=[Depends(request_memo_scope)])
def list_chains(
    session_id: str | None = Query(default=None, min_length=1, max_length=200),
    agent_id: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=200),
    user: dict = Depends(require_person_credential_for_agents),
) -> dict:
    """Your chains of handed-off work, newest first (`limit`, default 20), narrowed to those started in one conversation (`session_id`) or those one agent took part in (`agent_id`): which agents passed the work on (`agents`, in order, with `openable` false for an agent you cannot open), each step and where the chain stands. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoff_chains`."""
    try:
        return {"data": service.chains_for(str(user["id"]), session_id=session_id, agent_id=agent_id, limit=limit)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-handoff-chains/{chain_id}", response_model=ChainOut, dependencies=[Depends(request_memo_scope)])
def get_chain(chain_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """One chain of handed-off work: the agents in order, each step and where it stands. Only the person the chain works for; anyone else gets `404 handoff_chain_not_found`. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoff_chains`."""
    try:
        return service.chain_view(chain_id, str(user["id"]))
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-handoff-chains/{chain_id}/stop", response_model=ChainOut)
def stop_chain(chain_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """Stop a whole chain of handed-off work: every agent still working on it or waiting in it stops, handoffs waiting for your permission are dropped, and a note says what was stopped. Only the person the chain works for; anyone else gets `404 handoff_chain_not_found`. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoff_chains`."""
    try:
        return service.stop_chain(chain_id, str(user["id"]))
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


class HandoffPairOut(BaseModel):
    from_agent_id: str
    from_agent: str
    to_agent_id: str
    to_agent: str
    to_agent_owner: str | None = None
    allowed_at: str | None = None


class HandoffWaitingOut(BaseModel):
    handoff_id: str
    from_agent_id: str
    from_agent: str
    to_agent_id: str
    to_agent: str
    to_agent_owner: str | None = None
    goal: str
    origin: Literal["chat", "channel", "unattended"]
    created_at: str | None = None


class HandoffCandidateOut(BaseModel):
    id: str
    name: str
    owner: str | None = None


class HandoffPermissionListOut(BaseModel):
    data: list[HandoffPairOut]
    waiting: list[HandoffWaitingOut]
    candidates: list[HandoffCandidateOut]


class HandoffPermissionBody(BaseModel):
    from_agent: str = Field(min_length=1, max_length=200)
    to_agent: str = Field(min_length=1, max_length=200)


class HandoffPermissionAllowOut(HandoffPairOut):
    started: list[str]


@router.get(
    "/agent-handoff-permissions", response_model=HandoffPermissionListOut, dependencies=[Depends(request_memo_scope)]
)
def list_handoff_permissions(
    agent_id: str | None = Query(default=None, min_length=1, max_length=200),
    user: dict = Depends(require_person_credential_for_agents),
) -> dict:
    """The pairs of agents you allowed to hand work to each other (`data`, each with `allowed_at`, and `to_agent_owner`: the owner's name when the agent is someone else's), and handoffs waiting for you to allow them (`waiting`). With `agent_id` (an agent you may use, by id or slug), only the pairs where that agent hands work on, plus `candidates`: the agents it may still be allowed to hand work to, which are other agents of the same owner that you may use, and, with `agent_handoff_chains` on and the agent your own, the agents shared with you (each with `owner`). A permission is yours alone and is dropped when the handing agent changes owner. `404 handoff_agent_not_found` for an agent you cannot use. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoffs`."""
    try:
        return service.permissions_for(str(user["id"]), agent_ref=agent_id)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-handoff-permissions", response_model=HandoffPermissionAllowOut, status_code=201)
def allow_handoff_pair(body: HandoffPermissionBody, user: dict = Depends(require_human_credential)) -> dict:
    """Allow, ahead of time, one agent (`from_agent`, id or slug) to hand work to another (`to_agent`), so its handoffs to it, unattended ones included, start without asking. The other agent must be another agent of the same owner that you may use, or, with `agent_handoff_chains` on and `from_agent` your own, any agent you may use, an agent shared with you included (`403 handoff_agent_not_yours`, `404 handoff_agent_not_found`, `422 handoff_to_self`); without `agent_handoff_chains` only the handing agent's owner can allow (`403 handoff_owner_only`). Handoffs between the two that wait for you start now (`started`). Needs a web session or a full-surface personal token (`agnes agent handoff-permission allow`); a Claude connector, a CLI login token and an agent run cannot allow. Needs `agent_handoffs`."""
    try:
        return service.allow_pair(str(user["id"]), body.from_agent, body.to_agent)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.delete("/agent-handoff-permissions/{from_agent_id}/{to_agent_id}", status_code=204)
def revoke_handoff_pair(
    from_agent_id: str, to_agent_id: str, user: dict = Depends(require_person_credential_for_agents)
) -> Response:
    """Take back your permission for one agent to hand work to another: its next handoff to it asks you again, and an unattended run waits for your answer. `404 handoff_permission_not_found` when there is none. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoffs`."""
    try:
        service.revoke_pair(str(user["id"]), from_agent_id, to_agent_id)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
    return Response(status_code=204)
