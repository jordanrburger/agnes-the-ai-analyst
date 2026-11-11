from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.artifacts import _actor
from app.api.workflows import ValidationOut, require_workflows_authoring
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from src.workflows import bpmn
from src.workflows import service as workflows
from src.workflows.canonical import to_yaml

router = APIRouter(prefix="/api/workflows", tags=["workflows"], dependencies=[Depends(require_workflows_authoring)])


class BpmnImportBody(BaseModel):
    xml: str = Field(
        min_length=1,
        max_length=bpmn.MAX_BPMN_BYTES,
        description="The BPMN 2.0 file as XML text, at most 1 MB.",
    )
    process: str | None = Field(
        default=None,
        max_length=200,
        description="The id of the process to convert when the file holds several; the first executable one by default.",
    )


class BpmnElementOut(BaseModel):
    id: str
    type: str
    name: str
    outcome: str
    became: str | None = None
    reason: str | None = None
    step: str | None = None
    needs_binding: list[str]


class BpmnBindingOut(BaseModel):
    name: str
    kind: str
    placeholder: str
    lane: str | None = None
    used_by: list[str]
    hints: list[str] = Field(default_factory=list)


class BpmnReportOut(BaseModel):
    process: dict[str, str]
    summary: dict[str, int]
    elements: list[BpmnElementOut]
    bindings_to_fill: list[BpmnBindingOut]
    notes: list[str]


class BpmnImportOut(BaseModel):
    draft: dict[str, Any]
    yaml: str | None = Field(
        default=None, description="The draft as YAML; absent when the draft is not valid or too deeply nested."
    )
    report: BpmnReportOut
    validation: ValidationOut


@router.post("/bpmn-drafts", response_model=BpmnImportOut)
def import_bpmn(body: BpmnImportBody, user: Any = Depends(get_current_user)) -> dict:
    """Convert a BPMN 2.0 file into a workflow draft and a report of what each element became. Saves nothing."""
    try:
        imported = bpmn.convert_bpmn(body.xml, body.process)
    except bpmn.BpmnImportError as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_bpmn", "message": str(exc)}) from exc
    validation = workflows.validate(imported.draft, owner_user_id=human_id(user), actor=_actor(user))
    yaml_text = None
    if validation.valid:
        try:
            yaml_text = to_yaml(imported.draft)
        except RecursionError:
            yaml_text = None
    return {
        "draft": imported.draft,
        "yaml": yaml_text,
        "report": imported.report,
        "validation": validation.public(),
    }


__all__ = ["router"]
