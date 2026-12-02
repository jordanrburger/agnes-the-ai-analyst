from __future__ import annotations

from typing import Any

import anyio
import duckdb
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    DataAppDeployOut,
    DeployRequest,
    _feature_gate,
    _get_row_or_404,
    _reject_linked,
    _require_app_editor,
    require_data_app_authoring,
    run_recorded_deploy,
)
from app.auth.dependencies import _get_db, get_current_user, reject_keboola_header_credential
from src.audit_helpers import log_safe
from src.data_apps import deployments
from src.data_apps.git_repos import resolve_ref
from src.repositories import data_app_deployments_repo

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class DataAppDeploymentOut(BaseModel):
    id: str
    sha: str
    mode: str
    ref: str
    trigger: str
    triggered_by: str
    started_at: str | None = None
    finished_at: str | None = None
    state: str
    error: str
    rollback_of: str | None = None
    approval_state: str
    note: str = ""


class DataAppDeploymentDetailOut(DataAppDeploymentOut):
    deploy_check: dict[str, Any] | None = None
    log_tail: str


class DeploymentNoteRequest(BaseModel):
    note: str


class DeploymentApproveRequest(BaseModel):
    note: str | None = None


class DeploymentRollbackRequest(BaseModel):
    approve: bool = False


class DataAppDeploymentsOut(BaseModel):
    deployments: list[DataAppDeploymentOut]
    count: int


def _authorized_row(slug: str, user: dict) -> dict:
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    _reject_linked(row)
    return row


def _validated_note(note: str) -> str:
    note = note.strip()
    if len(note) > deployments.NOTE_MAX_CHARS:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_note", "max_length": deployments.NOTE_MAX_CHARS},
        )
    return note


def _deployment_or_404(app_id: str, deployment_id: str) -> dict:
    item = data_app_deployments_repo().get(app_id, deployment_id)
    if item is None:
        raise HTTPException(status_code=404, detail="deployment_not_found")
    return item


@router.get("/{slug}/deployments", response_model=DataAppDeploymentsOut)
def list_data_app_deployments(
    slug: str,
    limit: int = Query(deployments.LIST_DEFAULT_LIMIT, ge=1, le=deployments.LIST_MAX_LIMIT),
    user: dict = Depends(get_current_user),
):
    row = _authorized_row(slug, user)
    items = data_app_deployments_repo().list_for_app(row["id"], limit=limit)
    return {"deployments": [deployments.serialize(i) for i in items], "count": len(items)}


@router.get("/{slug}/deployments/{deployment_id}", response_model=DataAppDeploymentDetailOut)
async def get_data_app_deployment(slug: str, deployment_id: str, user: dict = Depends(get_current_user)):
    row = _authorized_row(slug, user)
    item = await run_in_threadpool(_deployment_or_404, row["id"], deployment_id)
    return deployments.serialize(item, full=True)


def _approve_for_rollback(row: dict, slug: str, deployment_id: str, user: dict) -> None:
    approved = data_app_deployments_repo().approve(row["id"], deployment_id, None)
    if approved is None:
        raise HTTPException(status_code=409, detail="rollback_target_not_deployed")
    log_safe(
        user_id=user["id"],
        action="data_app.deployment_approve",
        resource=f"data_app:{slug}",
        params={"deployment_id": deployment_id, "sha": approved["sha"], "with_rollback": True},
    )


def _take_back_rollback_approval(row: dict, slug: str, deployment_id: str, user: dict) -> None:
    revoked = data_app_deployments_repo().unapprove(row["id"], deployment_id)
    if revoked is None:
        return
    log_safe(
        user_id=user["id"],
        action="data_app.deployment_unapprove",
        resource=f"data_app:{slug}",
        params={"deployment_id": deployment_id, "sha": revoked["sha"], "reason": "rollback_failed"},
    )


@router.post(
    "/{slug}/deployments/{deployment_id}/rollback",
    dependencies=[Depends(reject_keboola_header_credential)],
    response_model=DataAppDeployOut,
    response_model_exclude_unset=True,
)
async def rollback_data_app_deployment(
    slug: str,
    deployment_id: str,
    payload: DeploymentRollbackRequest | None = Body(default=None),
    user: dict = Depends(require_data_app_authoring),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    row = _authorized_row(slug, user)
    target = await run_in_threadpool(_deployment_or_404, row["id"], deployment_id)
    if row.get("is_draft"):
        raise HTTPException(status_code=400, detail="prod_on_draft")
    if row["repo_mode"] == "external":
        raise HTTPException(status_code=400, detail="external_repo_sha_unsupported")
    if target["mode"] != "prod":
        raise HTTPException(status_code=409, detail="rollback_target_not_prod")
    if target["state"] not in ("succeeded", "superseded"):
        raise HTTPException(status_code=409, detail="rollback_target_not_deployed")
    approving = target["approval_state"] != "final"
    if approving and not (payload is not None and payload.approve):
        raise HTTPException(status_code=409, detail="rollback_target_not_approved")
    sha = target["sha"]
    if not sha or not await run_in_threadpool(resolve_ref, slug, sha):
        raise HTTPException(status_code=409, detail="rollback_sha_unavailable")
    if approving:
        await run_in_threadpool(_approve_for_rollback, row, slug, deployment_id, user)
    try:
        return await run_recorded_deploy(
            slug,
            DeployRequest(sha=sha),
            user,
            conn,
            row,
            trigger="rollback",
            rollback_of=deployment_id,
            audit_action="data_app.rollback",
        )
    except BaseException:
        if approving:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(_take_back_rollback_approval, row, slug, deployment_id, user)
        raise


@router.post(
    "/{slug}/deployments/{deployment_id}/approve",
    dependencies=[Depends(reject_keboola_header_credential)],
    response_model=DataAppDeploymentOut,
)
def approve_data_app_deployment(
    slug: str,
    deployment_id: str,
    payload: DeploymentApproveRequest | None = Body(default=None),
    user: dict = Depends(require_data_app_authoring),
):
    row = _authorized_row(slug, user)
    note = _validated_note(payload.note) if payload is not None and payload.note is not None else None
    target = _deployment_or_404(row["id"], deployment_id)
    if target["state"] not in ("succeeded", "superseded"):
        raise HTTPException(status_code=409, detail="approve_target_not_succeeded")
    if target["approval_state"] == "final":
        raise HTTPException(status_code=409, detail="approve_target_already_final")
    approved = data_app_deployments_repo().approve(row["id"], deployment_id, note)
    if approved is None:
        raise HTTPException(status_code=409, detail="approve_target_not_succeeded")
    log_safe(
        user_id=user["id"],
        action="data_app.deployment_approve",
        resource=f"data_app:{slug}",
        params={"deployment_id": deployment_id, "sha": approved["sha"]},
    )
    return deployments.serialize(approved)


@router.post(
    "/{slug}/deployments/{deployment_id}/unapprove",
    dependencies=[Depends(reject_keboola_header_credential)],
    response_model=DataAppDeploymentOut,
)
def unapprove_data_app_deployment(slug: str, deployment_id: str, user: dict = Depends(require_data_app_authoring)):
    row = _authorized_row(slug, user)
    target = _deployment_or_404(row["id"], deployment_id)
    if target["approval_state"] != "final":
        raise HTTPException(status_code=409, detail="unapprove_target_not_approved")
    revoked = data_app_deployments_repo().unapprove(row["id"], deployment_id)
    if revoked is None:
        raise HTTPException(status_code=409, detail="unapprove_target_not_approved")
    log_safe(
        user_id=user["id"],
        action="data_app.deployment_unapprove",
        resource=f"data_app:{slug}",
        params={"deployment_id": deployment_id, "sha": revoked["sha"]},
    )
    return deployments.serialize(revoked)


@router.patch(
    "/{slug}/deployments/{deployment_id}",
    dependencies=[Depends(reject_keboola_header_credential)],
    response_model=DataAppDeploymentOut,
)
def set_data_app_deployment_note(
    slug: str,
    deployment_id: str,
    payload: DeploymentNoteRequest,
    user: dict = Depends(require_data_app_authoring),
):
    row = _authorized_row(slug, user)
    note = _validated_note(payload.note)
    _deployment_or_404(row["id"], deployment_id)
    updated = data_app_deployments_repo().set_note(row["id"], deployment_id, note)
    if updated is None:
        raise HTTPException(status_code=404, detail="deployment_not_found")
    log_safe(
        user_id=user["id"],
        action="data_app.deployment_note",
        resource=f"data_app:{slug}",
        params={"deployment_id": deployment_id, "note_length": len(note)},
    )
    return deployments.serialize(updated)
