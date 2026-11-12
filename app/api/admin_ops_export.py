from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from src.audit_helpers import log_safe
from src.ops_export import provision, settings, status
from src.ops_export.provision import repo_dependency
from src.ops_export.schemas import (
    OpsExportRunAccepted,
    OpsExportSetupBody,
    OpsExportSetupResult,
    OpsExportStatus,
    OpsExportTokenBody,
    OpsExportTokenPresence,
)

router = APIRouter(prefix="/api/admin/ops-export", tags=["ops-export"])


def _refusal(exc: provision.Refused) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail())


@router.get("/status", response_model=OpsExportStatus)
def ops_export_status(user: dict = Depends(require_admin), _repo: Any = Depends(repo_dependency)) -> OpsExportStatus:
    """Export health: whether the export is on, the Storage host it writes to
    (never the token), the last attempt and success, the failure streak and
    the outcome of each table."""
    log_safe(user_id=user.get("id"), action="ops_export.status.read", resource="ops_export")
    return status.build()


@router.post("/runs", status_code=202, response_model=OpsExportRunAccepted)
def run_ops_export(
    days: int | None = Query(default=None, ge=1, le=90),
    user: dict = Depends(require_admin),
    _repo: Any = Depends(repo_dependency),
) -> dict:
    """Queue an export run now, ignoring the schedule. `days` widens the window
    re-sent for the daily tables (1 to 90); without it each table's own
    window applies."""
    from src.repositories import jobs_repo

    payload: dict[str, Any] = {"force": True, "trigger": "manual"}
    if days is not None:
        payload["days"] = days
    job = jobs_repo().enqueue(provision.JOB_KIND, payload, idempotency_key=provision.ENQUEUE_KEY_MANUAL)
    if job is None:
        raise HTTPException(status_code=409, detail={"error": "run_not_queued"})
    job_id = str(job["id"])
    log_safe(
        user_id=user["id"],
        action="ops_export.run_requested",
        resource="ops_export",
        params={"job_id": job_id, "days": days},
    )
    return {"job_id": job_id}


@router.post("/setup", response_model=OpsExportSetupResult)
def setup_ops_export(
    body: OpsExportSetupBody, user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)
) -> dict:
    """Configure the export by hand, once: write the destination settings and
    the Storage token, mark the instance provisioned and queue the first run.
    An explicit `ops_export.enabled: false` is never overwritten (`409
    opted_out`), and a provisioned instance refuses it (`409
    already_provisioned`): the destination is then changed only by the
    operator's provisioning call. A Keboola personal access token
    (`kbc_pat_...`) needs `project_id` (`422 project_id_required`)."""
    try:
        result = provision.provision(
            endpoint=body.endpoint,
            bucket=body.bucket,
            instance_slug=body.instance_slug,
            token=body.token,
            project_id=body.project_id,
            interval_hours=body.interval_hours,
            product_events=body.product_events,
            require_unprovisioned=True,
        )
    except provision.Refused as exc:
        raise _refusal(exc) from exc
    log_safe(
        user_id=user["id"],
        action="ops_export.setup",
        resource="ops_export",
        params={
            "bucket": body.bucket,
            "enabled_by_provision": result["enabled_by_provision"],
            "product_events_enabled_by_provision": result["product_events_enabled_by_provision"],
        },
    )
    return {**result, "status": status.build()}


@router.get("/token", response_model=OpsExportTokenPresence)
def get_ops_export_token(user: dict = Depends(require_admin), _repo: Any = Depends(repo_dependency)) -> dict:
    """Presence only, never a value."""
    from src.repositories import system_secrets_repo

    log_safe(user_id=user.get("id"), action="ops_export.token.read", resource=settings.VAULT_TOKEN)
    return {"has_value": system_secrets_repo().has(settings.VAULT_TOKEN)}


@router.put("/token", status_code=204)
def set_ops_export_token(
    body: OpsExportTokenBody, user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)
) -> None:
    """Store or rotate the Storage token in the vault. Write-only: the value is
    never returned or audited."""
    token = body.value.strip()
    if not token:
        raise HTTPException(status_code=400, detail={"error": "value_required"})
    try:
        provision.require_project_id(token, settings.settings()["project_id"])
        provision.store_token(token)
    except provision.Refused as exc:
        raise _refusal(exc) from exc
    log_safe(user_id=user["id"], action="ops_export.token.set", resource=settings.VAULT_TOKEN, params={})


@router.delete("/token", status_code=204)
def clear_ops_export_token(user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)) -> None:
    """Delete the Storage token and switch the export off. Clearing the token is
    the opt-out: `ops_export.enabled` is written as `false`, and no later
    provisioning turns it back on."""
    provision.clear_token()
    log_safe(user_id=user["id"], action="ops_export.token.clear", resource=settings.VAULT_TOKEN, params={})
