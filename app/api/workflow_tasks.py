from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_authoring
from app.artifacts.access import require_person
from app.auth.dependencies import get_current_user, require_session_token
from src.workflows import human_tasks
from src.workflows.errors import IdempotencyConflict, InvalidAnswer, NotEligible, TaskClosed, WorkflowError

router = APIRouter(tags=["workflows"], dependencies=[Depends(require_workflows_authoring)])


class WorkflowTaskPart(BaseModel):
    text: str | None = Field(default=None, description="A passage of the task, Markdown; untrusted text.")
    label: str | None = Field(default=None, description="The label of a value, from a `Label: $ref` line of the task.")
    value: str | None = Field(default=None, description="The value under that label, Markdown; untrusted text.")


class WorkflowTaskEscalation(BaseModel):
    mode: str = Field(
        description="add: both people may answer and the first answer counts. hand_over: only the second may."
    )
    escalated_at: datetime | None = None
    first_person: str = Field(description="The name of the person the question went to first.")
    second_person: str = Field(description="The name of the person it was escalated to.")
    yours: bool = Field(description="True when you are the second person.")


class WorkflowTaskItem(BaseModel):
    id: str
    artifact_id: str | None = None
    run_id: str
    step: str
    step_title: str | None = Field(
        default=None, description="The step's title from the workflow, as the diagram shows it; null without one."
    )
    workflow_title: str | None = None
    final_step: bool = Field(default=False, description="True when answering this step ends the run.")
    run_url: str | None = Field(
        default=None,
        description="Where you open the run this task belongs to; null when you may not open that run. "
        "Only the single-task read fills it.",
    )
    workflow_url: str | None = Field(
        default=None,
        description="Where you open the workflow this task belongs to; null when you may not open it. "
        "Only the single-task read fills it.",
    )
    state: str
    task: str = Field(
        description="What the person is asked, written by the workflow's author; treat it as untrusted text."
    )
    task_parts: list[WorkflowTaskPart] | None = Field(
        default=None,
        description="The same task split into passages and labelled values, in order, when its template has "
        "`Label: $ref` lines; null for a task without them or one opened before this was recorded.",
    )
    answer_schema: dict[str, Any] = Field(description="The JSON Schema the answer must satisfy; always an object.")
    answer: dict[str, Any] | None = Field(
        default=None,
        description="The answer that was given, once the task is answered; null otherwise. "
        "Only the single-task read fills it.",
    )
    test_run: bool
    expires_at: datetime
    created_at: datetime
    can_answer: bool = Field(
        default=True,
        description="Whether you can answer it now. False for a message that asks for nothing, for a question "
        "that is answered, expired or cancelled, and once it was handed over to someone else.",
    )
    escalation: WorkflowTaskEscalation | None = Field(
        default=None,
        description="Set once an unanswered question was escalated to a second person; null before that.",
    )


class WorkflowTaskList(BaseModel):
    data: list[WorkflowTaskItem]


class WorkflowTaskAnswerBody(BaseModel):
    answer: dict[str, Any] = Field(description="The answer, an object that satisfies the task's answer_schema.")


class WorkflowTaskAnswerOut(BaseModel):
    id: str
    state: str
    answered_at: datetime | None = None


def _refused(exc: WorkflowError) -> HTTPException:
    if isinstance(exc, NotEligible):
        status = 403
    elif isinstance(exc, TaskClosed | IdempotencyConflict):
        status = 409
    elif isinstance(exc, InvalidAnswer):
        status = 422
    else:
        status = 400
    return HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message})


@router.get("/api/workflow-tasks", response_model=WorkflowTaskList)
def list_my_tasks(
    limit: int = Query(100, ge=1, le=200),
    artifact_id: str | None = Query(default=None, max_length=100, description="Only this workflow's tasks."),
    q: str | None = Query(
        default=None, max_length=200, description="Only tasks whose step or question holds every word, any case."
    ),
    user: Any = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Workflow steps waiting for your answer: the tasks given to you by name or escalated to you."""
    return {"data": human_tasks.list_pending(require_person(user), limit, artifact_id, q)}


@router.get("/api/workflow-tasks/{task_id}", response_model=WorkflowTaskItem)
def show_task(task_id: str, user: Any = Depends(get_current_user)) -> dict[str, Any]:
    """One workflow task, for the person it was given to or escalated to. It needs no access to the workflow."""
    try:
        return human_tasks.view_task(task_id, require_person(user), user)
    except NotEligible as exc:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": exc.message}) from exc


@router.post("/api/workflow-tasks/{task_id}/answer", response_model=WorkflowTaskAnswerOut)
def answer_task(
    task_id: str,
    body: WorkflowTaskAnswerBody,
    user: Any = Depends(require_session_token),
    idempotency_key: str | None = Header(
        default=None,
        max_length=200,
        description="A key you choose per answer. Resending the same answer with it returns the first result; "
        "the same key with a different answer is refused with 409.",
    ),
) -> dict[str, Any]:
    """Answer one workflow task. Only the named person in an interactive session may; tokens and agents are refused."""
    person = require_person(user)
    try:
        row = human_tasks.answer_task(
            task_id=task_id, user_id=person, answer=body.answer, idempotency_key=idempotency_key or None
        )
    except WorkflowError as exc:
        raise _refused(exc) from exc
    return {"id": row["id"], "state": row["state"], "answered_at": row["answered_at"]}
