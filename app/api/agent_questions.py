from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.agent_tasks import _refuse, _session_run
from app.api.agent_topics import require_reporting_session
from app.api.agents_admin import _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_human_credential
from app.chat.agent_conversations import require_conversations_enabled, require_topics_enabled
from src.agent_tasks import questions
from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-questions"],
    dependencies=[
        Depends(require_agent_profiles_enabled),
        Depends(require_conversations_enabled),
        Depends(require_topics_enabled),
    ],
)


class AskBody(BaseModel):
    contact_email: str = Field(min_length=3, max_length=320)
    question: str = Field(min_length=1, max_length=4000)
    tried: str = Field(min_length=1, max_length=4000)


class AskOut(BaseModel):
    question_id: str
    state: str
    asked_of: str
    expires_at: str
    task_state: str
    replayed: bool
    message: str


class AnswerBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class AnswerOut(BaseModel):
    status: Literal["accepted", "late", "ignored"]
    reason: str | None = None


class ContactOut(BaseModel):
    agent_id: str
    user_id: str
    email: str
    name: str | None = None
    added_by_user_id: str
    added_at: datetime


class ContactListOut(BaseModel):
    data: list[ContactOut]


class ContactBody(BaseModel):
    consent: bool = False


class ContactAddedOut(ContactOut):
    created: bool


def _owned_agent(agent_id: str, user: dict, conn: Any) -> dict:
    return _load_agent(agent_id, user, conn, require_owner=True, allow_grantee=False)


@router.post("/agent-tasks/ask", response_model=AskOut)
def ask_agent_contact(
    body: AskBody,
    principal: tuple[str, str, str] = Depends(require_reporting_session),
) -> dict:
    """Ask the agent's owner or one of its contacts a question about the task this run holds, from inside a running unattended agent session. `tried` says what the agent already tried and is required. The task then waits for the answer and this run yields: every further tool and model call of the run is refused. One open question per task (`409 question_limit_reached` past the per-task cap), the contact must be the agent's owner, who is always askable, or on the agent's contact list and still able to run the agent (`403 contact_not_allowed`), `409 ask_requires_task` without a held task, `409 task_not_running`, `403 agent_paused`, `422 question_required|tried_required|question_too_long|tried_too_long`. A repeat from the same run returns the same question with `replayed: true`. The contact sees the question and what was tried, and nothing else from the owner's data."""
    session_id, caller_user_id, _email = principal
    run_id = _session_run(session_id)
    try:
        return questions.ask_contact(
            run_id=run_id,
            caller_user_id=caller_user_id,
            contact_email=body.contact_email,
            question=body.question,
            tried=body.tried,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-questions/{question_id}/answer", response_model=AnswerOut)
def answer_agent_question(
    question_id: str,
    body: AnswerBody,
    user: dict = Depends(require_human_credential),
) -> dict:
    """Answer a question an agent asked you. Only the person the question was addressed to, or a person it was handed over to when it stayed unanswered (the agent's backup, then the owner's manager line), can answer, with their own sign-in or personal access token; an agent's or sandbox's credential is refused and any other person gets `404 question_not_found`. The first answer counts and is recorded with who gave it. The question's state decides: an open question takes the answer (`accepted`) and its task continues; an expired one keeps the answer and shows it to the owner without reopening the task (`late`); an answered one ignores a second answer (`ignored`, `reason: already_answered`). The answer is shared with the agent's owner."""
    try:
        return questions.answer_question(question_id, user["id"], body.text)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/agents/{agent_id}/contacts", response_model=ContactListOut)
def list_agent_contacts(
    agent_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """The people this agent may ask questions: `{data}`. The agent's owner or an admin; anyone else gets `404 agent_not_found`."""
    agent = _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    return {"data": questions.list_contacts(agent["id"])}


@router.put("/agents/{agent_id}/contacts/{email}", response_model=ContactAddedOut)
def add_agent_contact(
    agent_id: str,
    email: str,
    body: ContactBody,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Let the agent ask a person questions. Send `{"consent": true}` to record that you agree the agent may share what it worked on with this person: the contact sees each question and what the agent already tried. The person must be able to run the agent (`409 contact_cannot_run_agent`), cannot be you (`422 contact_is_owner`) and must be an active user (`404 contact_user_not_found`). Adding a contact twice is harmless (`created: false`). The agent's owner only; anyone else gets `404 agent_not_found`."""
    agent = _owned_agent(agent_id, user, conn)
    if not body.consent:
        raise HTTPException(status_code=422, detail={"code": "consent_required"})
    try:
        view, created = questions.add_contact(agent=agent, actor_user_id=user["id"], email=email)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
    return {**view, "created": created}


@router.delete("/agents/{agent_id}/contacts/{email}", status_code=204)
def remove_agent_contact(
    agent_id: str,
    email: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> Response:
    """Stop letting the agent ask this person. Questions already open stay open and can still be answered. `404 contact_not_found` when the person is not a contact. The agent's owner only."""
    agent = _owned_agent(agent_id, user, conn)
    if not questions.remove_contact(agent=agent, email=email):
        raise HTTPException(status_code=404, detail={"code": "contact_not_found"})
    return Response(status_code=204)
