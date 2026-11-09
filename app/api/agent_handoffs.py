from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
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
    """Hand work to another agent and carry on, from a run of the handing agent. The other agent is one of the same owner, or, with `agent_handoff_chains` on, any agent the person the run works for may use. `agent` is the other agent's slug, id or name; `goal` says what to do and what done looks like; `context` is what it needs to know. The other agent works on it in the background as a task, as the owner, and its result is posted into the conversation where it was handed off (the owner's private conversation with the handing agent when that was a channel). From a run that holds a task, or an unattended run, the task waits for the result and continues with it (`waiting: true`): stop the run. Only the owner can hand work off: a turn someone else started is refused (`403 handoff_owner_only`). `404 handoff_agent_not_found` (with `candidates`), `403 handoff_agent_not_yours`, `422 handoff_to_self|goal_required|goal_too_long`, `409 handoff_agent_unavailable|handoff_depth_exceeded|handoff_from_answer_run`, `429 handoff_limit_open|handoff_daily_limit|handoff_budget_exhausted`. With `agent_handoff_chains` on: the target may be any agent the person may use, handed-off work may be handed on, a first handoff between two agents answers `status: needs_permission` until the person allows it, and `409 handoff_loop|handoff_chain_too_long|handoff_chain_stopped`."""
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
    """Allow, once, an agent to hand work to another agent you use; this handoff starts now and later ones between the same two agents start without asking. Only the person the handoff works for, with their own sign-in; anyone else gets `404 handoff_not_found`. A handoff already decided answers `changed: false`. `409 handoff_agent_unavailable` when you can no longer use the receiving agent. Needs a web session or a full-surface personal token (`agnes agent handoff allow`); a Claude connector, a CLI login token and an agent run cannot allow. Needs `agent_handoff_chains`."""
    try:
        return service.decide_permission(handoff_id, str(user["id"]), allow=True)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-handoffs/{handoff_id}/deny", response_model=PermissionDecisionOut)
def deny_handoff(handoff_id: str, user: dict = Depends(require_person_credential_for_agents)) -> dict:
    """Refuse a handoff that waits for your permission; nothing is handed over, and an agent task waiting for it continues without it. Only the person the handoff works for; anyone else gets `404 handoff_not_found`. With `agent_surface_parity` on, the person may also use the CLI token or their Claude connector; an agent run never can. Needs `agent_handoff_chains`."""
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
