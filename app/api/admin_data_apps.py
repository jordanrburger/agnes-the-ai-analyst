from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    DataAppServiceAccountRef,
    _delete_data_app_row,
    _feature_gate,
    _get_db,
    _get_row_or_404,
    _revoke_job_credentials,
    _runner,
    _service_account_ref,
    release_op_lease,
    require_op_lease,
    revoke_app_credentials_or_raise,
)
from app.auth.access import can_access, require_admin
from app.auth.dependencies import reject_keboola_header_credential
from app.auth.super_admin import require_super_admin_not_agent_token
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.data_apps import alerts as app_alerts
from src.data_apps.identity import data_identity_of, service_account_of
from src.data_apps.runner_client import RunnerError, RunnerUnavailable
from src.data_apps.usage import MAX_DAYS, counts_every_open
from src.repositories import (
    RequiresPostgresBackend,
    data_app_collaborators_repo,
    data_app_tables_repo,
    data_app_usage_repo,
    data_apps_repo,
    use_pg,
    users_repo,
)
from src.service_accounts import HUMAN_KIND

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/data-apps",
    tags=["admin-data-apps"],
    dependencies=[Depends(reject_keboola_header_credential)],
)


class AdminAppRow(BaseModel):
    slug: str
    name: str
    kind: str
    state: str
    owner_email: str
    data_identity: str
    created_at: datetime | None = None
    last_deploy_at: datetime | None = None
    last_request_at: datetime | None = None
    idle_days: int | None = None
    usage_tracking: bool = False
    opens_total: int | None = None
    opens_unique: int | None = None
    last_opened_at: datetime | None = None
    tables: int = 0
    trashed_at: datetime | None = None
    trashed_by_email: str | None = None
    service_account: DataAppServiceAccountRef | None = Field(
        default=None,
        description="The service account a service app runs as, with its name; null for every other app.",
    )


class AdminUsageResponse(BaseModel):
    apps: list[AdminAppRow]
    total: int
    days: int | None = None


class TransferRequest(BaseModel):
    to: str = Field(min_length=3, max_length=320)
    confirm_owner_data_access: bool = False


class TransferResponse(BaseModel):
    slug: str
    previous_owner_email: str
    new_owner_email: str
    drafts_moved: int
    redeploy_required: bool
    new_owner_can_deploy: bool
    notice: str


MAX_GC_PER_RUN = 25


class GcRequest(BaseModel):
    idle_days: int = Field(default=90, ge=7, le=3650)
    dry_run: bool = True
    confirm: bool = False
    slugs: list[str] | None = Field(default=None, max_length=MAX_GC_PER_RUN)
    delete_tables: bool = False
    trash: bool = False
    trash_days: int | None = Field(default=None, ge=1, le=3650)


class GcCandidate(BaseModel):
    slug: str
    name: str
    owner_email: str
    state: str
    idle_days: int
    tables: int = 0


class GcResponse(BaseModel):
    dry_run: bool
    trash: bool = False
    idle_days: int
    candidates: list[GcCandidate]
    deleted: list[str]
    failed: list[dict[str, str]]
    skipped: list[str] = Field(default_factory=list)
    remaining: int = 0
    delete_tables: bool = False
    tables_deleted: int = 0
    tables_kept: int = 0


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _owner_emails(rows: list[dict]) -> dict[str, str]:
    ids = list({r["owner_user_id"] for r in rows})
    found = users_repo().get_by_ids(ids)
    return {i: (found.get(i) or i) for i in ids}


def _idle_days(row: dict, now: datetime) -> int | None:
    basis = _aware(row.get("last_request_at")) or _aware(row.get("last_deploy_at")) or _aware(row.get("created_at"))
    if basis is None:
        return None
    return max(0, (now - basis).days)


def _table_counts() -> dict[str, int]:
    try:
        declared = data_app_tables_repo().list_all()
    except RequiresPostgresBackend:
        return {}
    counts: dict[str, int] = {}
    for row in declared:
        counts[row["app_id"]] = counts.get(row["app_id"], 0) + 1
    return counts


def _tables_left(app_id: str) -> int:
    try:
        return data_app_tables_repo().count_for_app(app_id)
    except RequiresPostgresBackend:
        return 0


def _notify_transfer(app: dict, previous_id: str, new_id: str, admin: dict) -> None:
    try:
        from app.notifications import publish_notification
        from src.notification_wording import person_name, row_body

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        by = person_name(admin, "An admin")
        name = " ".join((app.get("name") or "An app").split())
        publish_notification(
            new_id,
            {
                "kind": "data_app_transferred",
                "title": name,
                "body": row_body(
                    "Now yours" if service_account_of(app) is not None else "Now yours, redeploy it to start it", by
                ),
                "url": f"/apps/detail/{app['slug']}",
                "event_key": f"data_app_transferred:{app['id']}:{new_id}:{stamp}",
                "target_type": "data_app",
                "target_id": app["id"],
            },
        )
        publish_notification(
            previous_id,
            {
                "kind": "data_app_transferred_away",
                "title": name,
                "body": row_body("Ownership moved to someone else, you no longer have access", by),
                "event_key": f"data_app_transferred_away:{app['id']}:{previous_id}:{stamp}",
                "target_type": "data_app",
                "target_id": app["id"],
            },
        )
    except Exception:
        logger.warning("transfer: notices failed for %s", app.get("slug"), exc_info=True)


def _list_apps(*, include_trashed: bool = False, trashed_only: bool = False) -> list[dict]:
    rows = data_apps_repo().list(
        include_drafts=False, include_trashed=include_trashed, trashed_only=trashed_only, limit=100000
    )
    return [r for r in rows if r.get("state") != "linked_hidden"]


@router.get("/usage", response_model=AdminUsageResponse)
def admin_data_apps_usage(
    days: int | None = Query(default=None, ge=1, le=MAX_DAYS),
    service: bool = Query(default=False, description="Only service apps: hosted apps bound to a service account."),
    _admin: dict = Depends(require_admin),
) -> AdminUsageResponse:
    _feature_gate()
    if not switch_value("open_counts"):
        days = None
    since = None if days is None else datetime.now(UTC).date() - timedelta(days=days - 1)
    rows = _list_apps(include_trashed=True)
    if service:
        rows = [r for r in rows if service_account_of(r) is not None]
    emails = _owner_emails(rows)
    trasher_emails = users_repo().get_by_ids(list({r["trashed_by"] for r in rows if r.get("trashed_by")}))
    every_open = counts_every_open()
    if every_open:
        counted = {r["id"] for r in rows if r.get("repo_mode") != "linked"}
    else:
        counted = {r["id"] for r in rows if r.get("usage_tracking")}
    try:
        totals = data_app_usage_repo().totals(list(counted), every_open=every_open, since=since)
    except RequiresPostgresBackend:
        totals = {}
    table_counts = _table_counts()
    now = datetime.now(UTC)
    apps = []
    for r in rows:
        found = totals.get(r["id"], {}) if r["id"] in counted else None
        apps.append(
            AdminAppRow(
                slug=r["slug"],
                name=r["name"],
                kind="linked" if r.get("repo_mode") == "linked" else "hosted",
                state=r["state"],
                owner_email=emails[r["owner_user_id"]],
                data_identity=data_identity_of(r),
                created_at=_aware(r.get("created_at")),
                last_deploy_at=_aware(r.get("last_deploy_at")),
                last_request_at=_aware(r.get("last_request_at")),
                idle_days=None if r.get("repo_mode") == "linked" else _idle_days(r, now),
                usage_tracking=bool(r.get("usage_tracking")),
                opens_total=None if found is None else found.get("opens", 0),
                opens_unique=None if found is None else found.get("unique", 0),
                last_opened_at=None if found is None else _aware(found.get("last_opened_at")),
                tables=table_counts.get(r["id"], 0),
                trashed_at=_aware(r.get("trashed_at")),
                trashed_by_email=(trasher_emails.get(r["trashed_by"]) or r["trashed_by"])
                if r.get("trashed_by")
                else None,
                service_account=_service_account_ref(service_account_of(r)),
            )
        )
    apps.sort(key=lambda a: (a.idle_days is None, -(a.idle_days or 0)))
    log_safe(
        user_id=_admin["id"],
        action="data_app.admin_apps_read",
        resource="data_app:*",
        params={"count": len(apps), "service": service},
    )
    return AdminUsageResponse(apps=apps, total=len(apps), days=days)


@router.post("/{slug}/transfer-ownership", response_model=TransferResponse)
def transfer_data_app_ownership(
    slug: str,
    payload: TransferRequest,
    admin: dict = Depends(require_super_admin_not_agent_token),
) -> TransferResponse:
    _feature_gate()
    row = _get_row_or_404(slug, user=admin)
    if row.get("repo_mode") == "linked":
        raise HTTPException(status_code=400, detail="linked_app_has_no_owner_to_transfer")
    if row.get("is_draft"):
        raise HTTPException(status_code=400, detail="use_parent_app_slug")
    email = payload.to.strip()
    target = users_repo().get_by_email_ci(email)
    if not target or target.get("active") is False or (target.get("kind") or HUMAN_KIND) != HUMAN_KIND:
        raise HTTPException(status_code=422, detail={"error": "unknown_user", "email": email})
    new_id = str(target["id"])
    if new_id == row["owner_user_id"]:
        raise HTTPException(status_code=409, detail="already_owner")
    owner_mode = data_identity_of(row) == "owner"
    if owner_mode and not payload.confirm_owner_data_access:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "transfer_needs_confirmation",
                "message": (
                    "This app reads data with its owner's access. After the transfer it reads what "
                    f"{target.get('email') or email} can reach, and anyone who can open it sees that. "
                    "Resend with confirm_owner_data_access=true, or switch the app to viewer identity first."
                ),
            },
        )
    previous = users_repo().get_by_ids([row["owner_user_id"]]).get(row["owner_user_id"]) or row["owner_user_id"]
    held: list[tuple[str, str]] = []
    try:
        held.append((slug, require_op_lease(slug)))
        row = data_apps_repo().get(row["id"]) or row
        drafts = data_apps_repo().list_drafts(row["id"])
        for draft in drafts:
            held.append((draft["slug"], require_op_lease(draft["slug"])))
        drafts = data_apps_repo().list_drafts(row["id"])
        stopped_note = "Credentials revoked for an ownership transfer; redeploy to start it again."
        targets = ([row] if service_account_of(row) is None else []) + drafts
        for target_row in targets:
            try:
                revoke_app_credentials_or_raise(target_row)
                if target_row is row:
                    _revoke_job_credentials(row)
            except Exception as exc:
                logger.warning("transfer: credential revocation failed for %s", target_row["slug"], exc_info=True)
                raise HTTPException(status_code=503, detail="credential_revocation_failed") from exc
            data_apps_repo().update(target_row["id"], service_token_id="")
            try:
                _runner().stop(target_row["slug"], "recreate")
            except (RunnerUnavailable, RunnerError):
                logger.warning("transfer: runner stop failed for %s (continuing)", target_row["slug"])
            data_apps_repo().set_state(target_row["id"], "stopped", stopped_note)
        previous_owner_id = str(row["owner_user_id"])
        moved = data_apps_repo().transfer_owner(row["id"], new_id)
        app_alerts.on_owner_changed(row["id"], by_user_id=admin["id"])
        try:
            from src.data_apps import notifications_service

            notifications_service.close_for_user(row, previous_owner_id, "The app changed owner")
        except Exception:
            logger.warning("transfer: closing the app's notices failed for %s", slug, exc_info=True)
        try:
            collaborators = data_app_collaborators_repo()
            keep = [
                (r["principal_type"], r["principal_id"])
                for r in collaborators.list_for_app(row["id"])
                if not (r["principal_type"] == "user" and str(r["principal_id"]) == new_id)
            ]
            collaborators.replace_for_app(row["id"], keep, admin["id"])
        except RequiresPostgresBackend:
            pass
    finally:
        for held_slug, held_holder in reversed(held):
            release_op_lease(held_slug, held_holder)
    _notify_transfer(row, row["owner_user_id"], new_id, admin)
    can_deploy = bool(can_access(new_id, "data_app_authoring", "data_app_authoring"))
    notice = f"{previous} no longer has access to this app."
    if moved > 1:
        notice += (
            f" {moved - 1} {'draft' if moved == 2 else 'drafts'} moved with it, including any made by collaborators."
        )
    log_safe(
        user_id=admin["id"],
        action="data_app.transfer_ownership",
        resource=f"data_app:{slug}",
        params={
            "from": row["owner_user_id"],
            "to": new_id,
            "drafts_moved": max(0, moved - 1),
            "confirmed_owner_data_access": bool(owner_mode and payload.confirm_owner_data_access),
        },
    )
    return TransferResponse(
        slug=slug,
        previous_owner_email=str(previous),
        new_owner_email=str(target.get("email") or email),
        drafts_moved=max(0, moved - 1),
        redeploy_required=service_account_of(row) is None,
        new_owner_can_deploy=can_deploy,
        notice=notice,
    )


@router.post("/gc", response_model=GcResponse)
async def collect_idle_data_apps(
    payload: GcRequest,
    admin: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> GcResponse:
    _feature_gate()
    if not payload.dry_run and (not payload.confirm or not payload.slugs):
        raise HTTPException(status_code=400, detail="gc_needs_confirmation")
    now = datetime.now(UTC)
    window_days = payload.idle_days
    stale: list[tuple[dict, int]] = []
    if payload.trash:
        if not use_pg():
            raise HTTPException(status_code=501, detail="postgres_backend_required")
        from src.data_apps.trash import retention_days

        window_days = payload.trash_days or retention_days()
        if window_days <= 0:
            raise HTTPException(status_code=400, detail="trash_retention_off")
        rows = await run_in_threadpool(lambda: _list_apps(trashed_only=True))
        cutoff = timedelta(days=window_days)
        for r in rows:
            basis = _aware(r.get("trashed_at"))
            if basis is not None and now - basis >= cutoff:
                stale.append((r, (now - basis).days))
    else:
        rows = await run_in_threadpool(_list_apps)
        cutoff = timedelta(days=payload.idle_days)
        for r in rows:
            if r.get("repo_mode") == "linked" or r.get("state") == "deploying":
                continue
            basis = _aware(r.get("last_request_at")) or _aware(r.get("last_deploy_at")) or _aware(r.get("created_at"))
            if basis is not None and now - basis >= cutoff:
                stale.append((r, (now - basis).days))
    emails = await run_in_threadpool(_owner_emails, rows)
    table_counts = _table_counts()
    candidates = [
        GcCandidate(
            slug=r["slug"],
            name=r["name"],
            owner_email=emails[r["owner_user_id"]],
            state=r["state"],
            idle_days=days,
            tables=table_counts.get(r["id"], 0),
        )
        for r, days in sorted(stale, key=lambda item: -item[1])
    ]
    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    skipped: list[str] = []
    remaining = 0
    if not payload.dry_run:
        confirmed = set(payload.slugs or [])
        current = {c.slug for c in candidates}
        skipped = sorted(confirmed - current)
        to_delete = [c for c in candidates if c.slug in confirmed]
        remaining = max(0, len(candidates) - len(to_delete))
        for candidate in to_delete:
            try:
                await _delete_data_app_row(
                    candidate.slug,
                    admin,
                    conn,
                    payload.delete_tables,
                    require_trashed=payload.trash,
                    trashed_before=now - timedelta(days=window_days) if payload.trash else None,
                )
                deleted.append(candidate.slug)
            except HTTPException as exc:
                failed.append({"slug": candidate.slug, "error": str(exc.detail)})
            except Exception as exc:  # noqa: BLE001
                logger.warning("admin gc: could not delete %s: %s", candidate.slug, exc)
                failed.append({"slug": candidate.slug, "error": "internal_error"})
    app_ids = {r["slug"]: r["id"] for r, _ in stale}
    tables_deleted = 0
    tables_kept = 0
    for candidate in candidates:
        if candidate.slug not in deleted:
            continue
        left = _tables_left(app_ids[candidate.slug])
        if payload.delete_tables:
            tables_deleted += candidate.tables - left
            tables_kept += left
        else:
            tables_kept += candidate.tables
    log_safe(
        user_id=admin["id"],
        action="data_app.gc_run",
        resource="data_app:*",
        params={
            "idle_days": window_days,
            "trash": payload.trash,
            "dry_run": payload.dry_run,
            "candidates": len(candidates),
            "deleted": deleted,
            "failed": [f["slug"] for f in failed],
            "skipped": skipped,
            "delete_tables": payload.delete_tables,
        },
    )
    return GcResponse(
        dry_run=payload.dry_run,
        trash=payload.trash,
        idle_days=window_days,
        candidates=candidates[:MAX_GC_PER_RUN] if payload.dry_run else candidates,
        deleted=deleted,
        failed=failed,
        skipped=skipped,
        remaining=remaining if not payload.dry_run else max(0, len(candidates) - MAX_GC_PER_RUN),
        delete_tables=payload.delete_tables,
        tables_deleted=tables_deleted,
        tables_kept=tables_kept,
    )


class AutoscalingRunResponse(BaseModel):
    ran: bool
    reason: str | None = None
    run_id: str | None = None
    mode: str | None = None
    evaluated: int = 0
    actions: int = 0
    applied: int = 0
    notified: int = 0


@router.post("/autoscaling/passes", response_model=AutoscalingRunResponse)
async def run_autoscaling(admin: dict = Depends(require_admin)) -> AutoscalingRunResponse:
    from src.data_apps import autoscaling_run

    _feature_gate()
    result = await run_in_threadpool(autoscaling_run.run_once)
    return AutoscalingRunResponse(**result)


class ScalingDecision(BaseModel):
    slug: str
    run_id: str
    created_at: datetime
    mode: str
    criticality: int
    classification: str
    action: str
    reason: str
    from_size: str
    to_size: str | None = None
    applied: bool
    signals: dict[str, Any] = Field(default_factory=dict)


class ScalingDecisionsResponse(BaseModel):
    decisions: list[ScalingDecision]
    total: int


@router.get("/autoscaling/decisions", response_model=ScalingDecisionsResponse)
async def list_autoscaling_decisions(
    app: str | None = Query(None, description="Only this app's slug"),
    limit: int = Query(100, ge=1, le=500),
    admin: dict = Depends(require_admin),
) -> ScalingDecisionsResponse:
    from src.repositories import data_app_scaling_decisions_repo

    _feature_gate()
    if not switch_value("data_app_autoscaling"):
        raise HTTPException(status_code=404, detail="Autoscaling is not enabled on this instance")
    rows = await run_in_threadpool(lambda: data_app_scaling_decisions_repo().list(app_slug=app, limit=limit))
    decisions = [ScalingDecision(**{k: v for k, v in row.items() if k not in ("id", "app_id")}) for row in rows]
    return ScalingDecisionsResponse(decisions=decisions, total=len(decisions))
