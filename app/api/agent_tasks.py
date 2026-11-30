from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.agent_topics import require_reporting_session
from app.api.agents_admin import _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_human_credential
from app.chat.agent_conversations import require_conversations_enabled, require_topics_enabled
from app.cursor import MAX_OFFSET
from src.agent_tasks.commands import (
    TASK_RUN_KINDS,
    TaskRefusal,
    cancel_task,
    continue_task,
    retry_task,
    task_view,
    wait_task,
)
from src.chief_of_staff.provisioning import require_enabled as chief_of_staff_require_enabled
from src.repositories import agent_runs_repo, agent_tasks_repo, agents_repo, chat_session_repo
from src.source_access.outside_text import session_is_outside_text

logger = logging.getLogger(__name__)

LIST_MAX_PAGE_SIZE = 200
STATES = ("queued", "running", "waiting_for_answer", "done", "failed", "cancelled")

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-tasks"],
    dependencies=[
        Depends(require_agent_profiles_enabled),
        Depends(require_conversations_enabled),
        Depends(require_topics_enabled),
    ],
)


class TaskOut(BaseModel):
    id: str
    agent_id: str
    subject_id: str
    label: str
    state: str
    topic_id: str
    failures: int
    attempt: int
    next_attempt_at: datetime
    note: str | None = None
    end_code: str | None = None
    result_message_id: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    outside_text: bool = False


class TaskListOut(BaseModel):
    data: list[TaskOut]
    has_more: bool


class ContinueTaskBody(BaseModel):
    subject_id: str = Field(min_length=1, max_length=200)
    label: str = Field(default="", max_length=400)


class TaskHistoryItem(BaseModel):
    task_id: str
    state: str
    end_code: str | None = None
    finished_at: str | None = None
    result: str | None = None


class TaskContact(BaseModel):
    email: str
    name: str | None = None


class TaskQuestion(BaseModel):
    question_id: str
    state: str
    asked_of: str | None = None
    question: str
    tried: str
    asked_at: str
    expires_at: str
    answer: str | None = None
    note: str | None = None
    handed_to: list[dict[str, str | None]] | None = None


class WaitTaskBody(BaseModel):
    until: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=4000)


class WaitTaskOut(BaseModel):
    task_id: str
    state: str
    until: str
    until_local: str
    timezone: str
    note: str
    replayed: bool
    message: str


class ContinueTaskOut(BaseModel):
    task_id: str
    state: str
    bound: bool
    yielded: bool
    subject_id: str
    label: str
    topic_id: str
    attempt: int
    failures: int
    history: list[TaskHistoryItem]
    contacts: list[TaskContact] = Field(default_factory=list)
    question: TaskQuestion | None = None
    earlier_questions: list[TaskQuestion] = Field(default_factory=list)
    note: str | None = None
    message: str


def _refuse(exc: TaskRefusal) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code})


def _task_for_human(task_id: str, user: dict, conn: Any, *, require_owner: bool) -> dict:
    task = agent_tasks_repo().get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail={"code": "task_not_found"})
    try:
        _load_agent(task["agent_id"], user, conn, require_owner=require_owner, allow_grantee=False)
    except HTTPException as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(status_code=404, detail={"code": "task_not_found"}) from exc
        raise
    return task


def _session_run(session_id: str) -> str:
    from src.repositories import agent_runs_repo

    run_id = agent_runs_repo().open_run_id_for_session(session_id)
    if not run_id:
        raise HTTPException(status_code=409, detail={"code": "task_requires_run"})
    return run_id


@router.get("/agents/{agent_id}/tasks", response_model=TaskListOut)
def list_agent_tasks(
    agent_id: str,
    state: list[str] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=LIST_MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """The tasks of one agent, newest first: `{data, has_more}`. Filter with `state` (repeatable: queued, running, waiting_for_answer, done, failed, cancelled); page with `limit` and `offset`. The agent's owner or an admin only; anyone else gets `404 agent_not_found`."""
    agent = _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    wanted = [s for s in (state or []) if s in STATES]
    if state and not wanted:
        raise HTTPException(status_code=422, detail={"code": "invalid_task_state"})
    rows = agent_tasks_repo().list_for_agent(agent["id"], states=wanted or None, limit=limit + 1, offset=offset)
    return {"data": [task_view(r) for r in rows[:limit]], "has_more": len(rows) > limit}


@router.post("/agent-tasks/{task_id}/cancel", response_model=TaskOut)
def cancel_agent_task(
    task_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Cancel a task that is not finished. In one transaction the task is marked cancelled and the run working on it is flagged for cancellation; the run is then signalled and stopped, and the task is never retried. Cancelling a finished task is harmless and returns it. The agent's owner or an admin only; anyone else gets `404 task_not_found`."""
    _task_for_human(task_id, user, conn, require_owner=False)
    try:
        return task_view(cancel_task(task_id, user["id"]))
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-tasks/{task_id}/retry", response_model=TaskOut)
def retry_agent_task(
    task_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Queue a failed task again with its failures reset; the task sweep starts it in a new run. `409 task_not_failed` for any other state, `409 subject_has_open_task` when a newer task for the subject is open, `409 autonomous_agent_disabled` while the switch is off. The agent's owner only (an admin only for the system agents an admin may manage); anyone else gets `404 task_not_found`."""
    _task_for_human(task_id, user, conn, require_owner=True)
    try:
        return task_view(retry_task(task_id))
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-tasks/continue", response_model=ContinueTaskOut)
def continue_agent_task(
    body: ContinueTaskBody,
    principal: tuple[str, str, str] = Depends(require_reporting_session),
) -> dict:
    """Open or continue the task for one subject, from inside a running unattended agent session. `subject_id` is the stable identifier of the subject in the data, `label` is only its display name. The run that gets the task (`bound: true`) works on it and delivers its result with `post_to_conversation(final=true)`; a run that gets `bound: false` leaves it alone (another run holds it, or it is queued for its own run). A run is bound to at most one task; another subject is queued unbound (`409 run_holds_task` only after the run delivered). `409 autonomous_agent_disabled`, `403 agent_paused`, `409 topic_limit_reached`. The person and agent come from the session."""
    session_id, caller_user_id, _email = principal
    run_id = _session_run(session_id)
    try:
        return continue_task(run_id=run_id, caller_user_id=caller_user_id, subject_id=body.subject_id, label=body.label)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post(
    "/agent-tasks/wait", response_model=WaitTaskOut, dependencies=[Depends(chief_of_staff_require_enabled)]
)
def wait_agent_task(
    body: WaitTaskBody,
    principal: tuple[str, str, str] = Depends(require_reporting_session),
) -> dict:
    """Pause the task this run holds until a later time, from inside a running unattended agent session. `until` is an ISO time (a naive one is read in the owner's time zone), a relative value (`2h`, `30m`, `3d`, `in 2 hours`), a clock time (`16:00`, `today 16:00`, `tomorrow 09:00`) or a weekday (`monday 09:00`); it must lie in the future and within `autonomous_agent.task_wait_max_days` (default 30). `note` is kept for the run that continues the task and shown to it as data. The task goes back to `queued` with `next_attempt_at = until`, the owner's topic gets a short line saying when the agent continues, and this run yields: every further tool and model call of the run is refused. `409 wait_requires_task` without a held task, `409 task_already_delivered` after a delivery or a question, `409 task_not_running`, `403 agent_paused`, `422 until_required|until_invalid|until_in_past|until_too_far`. A repeat from the same run returns the same receipt with `replayed: true`."""
    session_id, caller_user_id, _email = principal
    run_id = _session_run(session_id)
    try:
        return wait_task(run_id=run_id, caller_user_id=caller_user_id, until=body.until, note=body.note)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agent-tasks", response_model=TaskListOut)
def list_session_agent_tasks(
    state: list[str] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=LIST_MAX_PAGE_SIZE),
    principal: tuple[str, str, str] = Depends(require_reporting_session),
) -> dict:
    """The tasks of the agent the calling session belongs to, newest first, for the agent itself to see what is open. Only a live unattended run of the agent's owner may read them (`403 task_run_owner_mismatch`, `403 task_requires_unattended_run`, `409 task_requires_run`)."""
    session_id, caller_user_id, _email = principal
    session = chat_session_repo().get_session(session_id)
    agent = agents_repo().get_by_id(session.agent_id) if session is not None and session.agent_id else None
    if agent is None:
        raise HTTPException(status_code=409, detail={"code": "task_requires_run"})
    if str(agent["owner_user_id"]) != str(caller_user_id):
        raise HTTPException(status_code=403, detail={"code": "task_run_owner_mismatch"})
    run = agent_runs_repo().get(_session_run(session_id))
    if run is None or run.get("trigger_kind") not in TASK_RUN_KINDS or run.get("agent_id") != agent["id"]:
        raise HTTPException(status_code=403, detail={"code": "task_requires_unattended_run"})
    if str(run.get("owner_user_id")) != str(agent["owner_user_id"]):
        raise HTTPException(status_code=403, detail={"code": "task_run_owner_mismatch"})
    wanted = [s for s in (state or []) if s in STATES]
    hide = not session_is_outside_text(session)
    rows = agent_tasks_repo().list_for_agent(agent["id"], states=wanted or None, limit=limit + 1)
    return {"data": [task_view(r, hide_outside_text=hide) for r in rows[:limit]], "has_more": len(rows) > limit}
