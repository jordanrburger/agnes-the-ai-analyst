from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _translate
from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import require_session_token
from app.auth.human_witnessed import deny_non_human
from app.auth.session_principal import PRINCIPAL_TYPES
from src.artifacts import action_runs, actions
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe
from src.repositories import report_action_runs_repo

router = APIRouter(tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])

_require_read = require_artifact_level("read")


class ActionDeclaration(BaseModel):
    id: str
    label: str
    inputs: dict[str, str]
    agent: dict[str, Any] | None = None
    runnable: bool | None = None
    reason: str | None = None


class ActionsList(BaseModel):
    version: int | None = None
    actions: list[ActionDeclaration]


class ActionRun(BaseModel):
    id: str
    artifact_id: str
    version: int
    action_id: str
    status: str
    scope: str
    external_link: str | None = None
    error_code: str | None = None
    created_at: str | None = None
    confirmed_at: str | None = None
    finished_at: str | None = None
    mine: bool
    session_id: str | None = None
    payload_hash: str | None = None
    task: str | None = None
    inputs: list[dict[str, Any]] | None = None
    agent: dict[str, Any] | None = None
    prepared_expires_at: str | None = None
    payload_withheld: bool | None = None
    approval: dict[str, Any] | None = None
    action_label: str | None = None


class ActionPreview(BaseModel):
    id: str
    artifact_id: str
    share_id: str | None = None
    version: int
    action_id: str
    action_label: str | None = None
    task: str | None = None
    inputs: list[dict[str, Any]]
    agent: dict[str, Any] | None = None
    expires_at: str | None = None


class PrepareBody(BaseModel):
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="The version number the reader's page was rendered from; a different head is refused with 409.",
    )
    results: dict[str, str] = Field(
        default_factory=dict,
        max_length=16,
        description="Input alias to the id of a result you are looking at in the report; omitted aliases use the "
        "report's current numbers for that query.",
    )


def _person(user: Any, request: Request, *, what: str | None = None) -> dict:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "principal_not_supported",
                "message": "report actions belong to a signed-in person, not to an agent's own tool call",
            },
        )
    if what is not None:
        deny_non_human(user, request, what=what)
    return user


def _gate() -> None:
    report_action_runs_repo()
    try:
        actions.require_enabled()
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/api/artifacts/{artifact_id}/actions", response_model=ActionsList)
def list_actions(artifact_id: str, ctx: Any = Depends(_require_read)) -> dict:
    """The actions the artifact's head version declares: id, label and the input aliases each needs."""
    user, pub, _level = ctx
    _gate()
    from src.repositories import artifacts_repo

    number = pub.get("head_version")
    version = artifacts_repo().get_version(pub["id"], int(number)) if number else None
    view = actions.public_view((version or {}).get("actions"))
    if version and isinstance(user, dict):
        declared = {a["id"]: a for a in version.get("actions") or []}
        for entry in view:
            entry.update(action_runs.describe(version, declared[entry["id"]], user))
    return {"version": number, "actions": view}


@router.post(
    "/api/artifacts/{artifact_id}/actions/{action_id}/prepare",
    status_code=200,
    response_model=ActionPreview,
)
def prepare_action(
    artifact_id: str,
    action_id: str,
    body: PrepareBody,
    request: Request,
    ctx: Any = Depends(_require_read),
    _session: dict = Depends(require_session_token),
) -> dict:
    """Resolve the action's inputs from your own server-held results and freeze the task, with your numbers in it,
    as a private preview. Nothing is sent: opening the preview in chat pre-fills the composer for you to read,
    edit and send."""
    user, pub, _level = ctx
    reader = _person(user, request, what="Preparing a report action is")
    _gate()
    try:
        out = action_runs.prepare(pub, reader, action_id, body.results, request, body.expected_version)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.action.prepare",
        resource=pub["id"],
        params={"action_id": action_id, "preview_id": out["id"]},
    )
    return out


@router.get(
    "/api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}",
    response_model=ActionPreview,
)
def read_action_preview(
    artifact_id: str,
    action_id: str,
    preview_id: str,
    request: Request,
    response: Response,
    ctx: Any = Depends(_require_read),
) -> dict:
    """The frozen task of a preview you prepared, exactly as it was prepared. Refused when the preview is not
    yours, belongs to another action, expired, the report was republished, or you lost access to the numbers or
    the agent. Never re-runs a query."""
    user, pub, _level = ctx
    reader = _person(user, request)
    _gate()
    response.headers["Cache-Control"] = "no-store"
    try:
        run = action_runs.load_preview(pub, reader, action_id, preview_id, request)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.action.read",
        resource=pub["id"],
        params={"action_id": action_id, "preview_id": preview_id},
    )
    return action_runs.preview_view(run, pub)


def _retired() -> HTTPException:
    return HTTPException(
        status_code=410,
        detail={
            "error": "report_action_execution_retired",
            "message": "report actions no longer run an agent for you",
            "hint": "prepare the action and open it in chat, then review and send the task yourself",
        },
    )


@router.post("/api/artifacts/{artifact_id}/action-runs/{run_id}/confirm", status_code=410, deprecated=True)
def confirm_action(artifact_id: str, run_id: str, ctx: Any = Depends(_require_read)) -> None:
    """Retired: a report action opens a pre-filled chat instead of running an agent. Always `410
    report_action_execution_retired`."""
    raise _retired()


@router.get(
    "/api/artifacts/{artifact_id}/action-runs/{run_id}", response_model=ActionRun, response_model_exclude_unset=True
)
def action_run_status(artifact_id: str, run_id: str, request: Request, ctx: Any = Depends(_require_read)) -> dict:
    """One action run: its status, external link and, for the reader who confirmed it, the frozen task."""
    user, pub, _level = ctx
    reader = _person(user, request)
    _gate()
    try:
        out = action_runs.status(pub, reader, run_id, request)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.action.read",
        resource=pub["id"],
        params={"run_id": run_id, "status": out["status"], "withheld": bool(out.get("payload_withheld"))},
    )
    return out


@router.post("/api/artifacts/{artifact_id}/action-runs/{run_id}/approval", status_code=410, deprecated=True)
def answer_action_approval(artifact_id: str, run_id: str, ctx: Any = Depends(_require_read)) -> None:
    """Retired: a report action opens a pre-filled chat instead of running an agent. Always `410
    report_action_execution_retired`."""
    raise _retired()
