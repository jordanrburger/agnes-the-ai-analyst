from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.agent_exchanges import require_asking_principal
from app.api.agent_topics import require_posting_session
from app.auth.access import require_agent_profiles_enabled
from src.agent_handoffs import service, settings
from src.agent_tasks.commands import TaskRefusal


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
    status: Literal["handed_off"]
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
    status: Literal["queued", "working", "retrying", "done", "failed"]
    status_text: str
    result: str | None = None
    session_id: str | None = None
    created_at: str | None = None
    finished_at: str | None = None


class HandoffListOut(BaseModel):
    data: list[HandoffView]


@router.post("/agent-handoffs", response_model=HandoffOut, status_code=201)
def hand_off(body: HandoffBody, principal: tuple[str, str, str] = Depends(require_posting_session)) -> dict:
    """Hand work to another agent of the same owner and carry on, from a run of the handing agent. `agent` is the other agent's slug, id or name; `goal` says what to do and what done looks like; `context` is what it needs to know. The other agent works on it in the background as a task, as the owner, and its result is posted into the conversation where it was handed off (the owner's private conversation with the handing agent when that was a channel). From a run that holds a task, or an unattended run, the task waits for the result and continues with it (`waiting: true`): stop the run. Only the owner can hand work off: a turn someone else started is refused (`403 handoff_owner_only`). `404 handoff_agent_not_found` (with `candidates`), `403 handoff_agent_not_yours`, `422 handoff_to_self|goal_required|goal_too_long`, `409 handoff_agent_unavailable|handoff_depth_exceeded|handoff_from_answer_run`, `429 handoff_limit_open|handoff_daily_limit|handoff_budget_exhausted`."""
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
    """Work handed between one person's agents, newest first, with where each stands (`status`: `queued`, `working`, `retrying`, `done` with the `result`, `failed`) and the conversation the result goes to. From an agent's run: the handoffs this agent made or got, for its owner only. With a person's own sign-in: all handoffs between their agents."""
    session_id, caller_user_id, _email = principal
    try:
        if session_id:
            return {"data": service.list_for_session(session_id, caller_user_id, limit=limit)}
        return {"data": service.list_for_user(caller_user_id, limit=limit)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
