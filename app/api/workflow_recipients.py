from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_surface
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level
from app.auth.dependencies import get_current_user


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts), Depends(require_workflows_surface)])

_require_manage = require_artifact_level("manage")


class RecipientsPreviewIn(BaseModel):
    step: str = Field(min_length=1, max_length=100, description="The agnes.recipients step to preview.")
    version: int | None = Field(default=None, ge=1, description="The saved version; omitted, the newest one.")


class PreviewRecipient(BaseModel):
    key: str
    name: str | None = None
    email: str | None = None
    phone: str | None = None


class SkippedRow(BaseModel):
    key: str | None = None
    reason: str


class RecipientsPreviewOut(BaseModel):
    step: str
    count: int = Field(description="How many people the step would contact now.")
    cap: int = Field(description="The most it may contact in one run: its max, cut to the instance limit.")
    over_cap: bool = Field(description="True when a run now would fail before anyone is contacted.")
    truncated: bool
    recipients: list[PreviewRecipient] = Field(description="The first 100 of them.")
    skipped: list[SkippedRow] = Field(description="Rows left out (no key, no valid address, a duplicate), first 100.")
    skipped_count: int
    sources: list[str]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


@router.post("/api/workflows/{artifact_id}/recipients-preview", response_model=RecipientsPreviewOut)
def preview_recipients(artifact_id: str, body: RecipientsPreviewIn, ctx: Any = Depends(_require_manage)) -> dict:
    """Who a recipients step would contact if it ran now: its query, run read-only with the owner's data access. Nothing is sent. The owner only."""
    from src.repositories import workflows_repo
    from src.workflows.actions.recipients import PreviewRefused, preview

    user, pub, _level = ctx
    pub_access.require_person(user)
    workflow = workflows_repo().get(pub["id"])
    if workflow is None:
        raise _error(404, "not_a_workflow", "this artifact is not a workflow")
    if workflow["owner_user_id"] != human_id(user):
        raise _error(403, "not_owner", "only the workflow's owner previews who it would contact")
    repo = workflows_repo()
    version = repo.get_version(pub["id"], body.version) if body.version else repo.latest_version(pub["id"])
    if version is None or not isinstance(version.get("definition"), dict):
        raise _error(404, "version_not_found", "no such saved version")
    try:
        return preview(version["definition"], body.step, workflow["owner_user_id"])
    except PreviewRefused as exc:
        status = 404 if exc.code == "step_not_recipients" else 409
        raise _error(status, exc.code, exc.message) from exc
