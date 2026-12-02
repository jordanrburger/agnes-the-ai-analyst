from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_surface
from app.artifacts import access as pub_access
from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import log_safe
from src.service_accounts import is_person
from src.workflows import form_runs
from src.workflows.engine.runs import RunRefused


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts), Depends(require_workflows_surface)])


class FormOut(BaseModel):
    artifact_id: str
    title: str | None = None
    workflow: str | None = None
    goal: str | None = None
    activation_id: str = Field(description="Send this back with the submission; a newer activation refuses it.")
    schema_digest: str
    fields: dict[str, Any] = Field(
        description="The form as a JSON Schema object: flat properties of string, number, integer, boolean or enum."
    )
    can_submit: bool = Field(description="False while the workflow is paused.")
    can_open_workflow: bool = Field(
        default=False, description="True when you may open the workflow's own page; a submitter usually may not."
    )


class FormSubmit(BaseModel):
    activation_id: str = Field(max_length=100, description="The activation_id the form was read with.")
    input: dict[str, Any] = Field(description="The answers, an object that satisfies the form's fields.")
    idempotency_key: str = Field(
        min_length=1,
        max_length=128,
        description="Send the same key and input again to get the same run back instead of starting another.",
    )


class FormReceipt(BaseModel):
    run_id: str
    state: str | None = None
    submitted_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class FormSubmitOut(FormReceipt):
    created: bool


class FormRunsOut(BaseModel):
    data: list[FormReceipt]


def _person(user: Any) -> str:
    person = pub_access.require_person(user)
    if not is_person(user):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "principal_not_supported",
                "message": "a service account or system identity cannot use a workflow form",
            },
        )
    return person


def _refused(exc: RunRefused) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
    return HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}, headers=headers)


@router.get("/api/workflows/{artifact_id}/form", response_model=FormOut)
def show_form(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict[str, Any]:
    """The form that starts this workflow, for its owner or a person named to submit it. Anyone else is told there is no such form."""
    person = _person(user)
    try:
        form = form_runs.show_form(caller_user_id=person, artifact_id=artifact_id)
    except RunRefused as exc:
        raise _refused(exc) from exc
    return {**form, "can_open_workflow": _can_open_workflow(user, person, artifact_id)}


def _can_open_workflow(user: Any, person: str, artifact_id: str) -> bool:
    from datetime import UTC

    from src.repositories import artifacts_repo, workflow_authority_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None:
        return False
    if pub_access.effective_level(user, artifact) is not None:
        return True
    return artifact.get("status") != "trashed" and workflow_authority_repo().is_active_deputy(
        artifact_id, person, datetime.now(UTC)
    )


@router.post(
    "/api/workflows/{artifact_id}/form-runs",
    status_code=201,
    response_model=FormSubmitOut,
    responses={200: {"model": FormSubmitOut, "description": "The same submission was already accepted"}},
)
def submit_form(
    artifact_id: str, body: FormSubmit, response: Response, user: Any = Depends(require_person_credential)
) -> dict[str, Any]:
    """Submit the form and start a live run with the workflow owner's authority. Only a person's own credential may; an agent or shared-session credential is refused."""
    person = _person(user)
    try:
        result = form_runs.submit_form(
            caller_user_id=person,
            artifact_id=artifact_id,
            activation_id=body.activation_id,
            raw_input=body.input,
            idempotency_key=body.idempotency_key,
        )
    except RunRefused as exc:
        raise _refused(exc) from exc
    if not result["created"]:
        response.status_code = 200
    log_safe(
        user_id=person,
        action="workflow.run.form",
        resource=result["run_id"],
        params={"artifact_id": artifact_id, "created": result["created"]},
    )
    return result


@router.get("/api/workflows/{artifact_id}/form-runs", response_model=FormRunsOut)
def list_form_runs(
    artifact_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    user: Any = Depends(require_person_credential),
) -> dict[str, Any]:
    """Your own submissions of this form as receipts: run id, state and times, nothing else. The owner sees everyone's."""
    person = _person(user)
    try:
        return {"data": form_runs.list_receipts(caller_user_id=person, artifact_id=artifact_id, limit=limit)}
    except RunRefused as exc:
        raise _refused(exc) from exc


__all__ = ["router"]
