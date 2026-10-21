from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import (
    _feature_gate,
    _get_db,
    _get_row_or_404,
    _revoke_service_token,
    delete_data_app,
    release_op_lease,
    require_op_lease,
)
from app.auth.access import can_access, require_admin
from app.auth.dependencies import reject_keboola_header_credential
from src.audit_helpers import log_safe
from src.data_apps.identity import data_identity_of
from src.repositories import (
    RequiresPostgresBackend,
    data_app_collaborators_repo,
    data_app_usage_repo,
    data_apps_repo,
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


class AdminUsageResponse(BaseModel):
    apps: list[AdminAppRow]
    total: int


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


class GcRequest(BaseModel):
    idle_days: int = Field(default=90, ge=7, le=3650)
    dry_run: bool = True
    confirm: bool = False


class GcCandidate(BaseModel):
    slug: str
    name: str
    owner_email: str
    state: str
    idle_days: int


class GcResponse(BaseModel):
    dry_run: bool
    idle_days: int
    candidates: list[GcCandidate]
    deleted: list[str]
    failed: list[dict[str, str]]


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


def _list_apps() -> list[dict]:
    return [r for r in data_apps_repo().list(include_drafts=False, limit=100000) if r.get("state") != "linked_hidden"]


@router.get("/usage", response_model=AdminUsageResponse)
def admin_data_apps_usage(_admin: dict = Depends(require_admin)) -> AdminUsageResponse:
    _feature_gate()
    rows = _list_apps()
    emails = _owner_emails(rows)
    tracked = [r["id"] for r in rows if r.get("usage_tracking")]
    try:
        totals = data_app_usage_repo().totals(tracked)
    except RequiresPostgresBackend:
        totals = {}
    now = datetime.now(UTC)
    apps = []
    for r in rows:
        found = totals.get(r["id"])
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
                idle_days=_idle_days(r, now),
                usage_tracking=bool(r.get("usage_tracking")),
                opens_total=found["opens"] if found else None,
                opens_unique=found["unique"] if found else None,
            )
        )
    apps.sort(key=lambda a: (a.idle_days is None, -(a.idle_days or 0)))
    return AdminUsageResponse(apps=apps, total=len(apps))


@router.post("/{slug}/transfer-ownership", response_model=TransferResponse)
def transfer_data_app_ownership(
    slug: str,
    payload: TransferRequest,
    admin: dict = Depends(require_admin),
) -> TransferResponse:
    _feature_gate()
    row = _get_row_or_404(slug)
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
    holder = require_op_lease(slug)
    try:
        moved = data_apps_repo().transfer_owner(row["id"], new_id)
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
        _revoke_service_token(row)
        data_apps_repo().update(row["id"], service_token_id=None)
        data_apps_repo().set_state(row["id"], row["state"], "Ownership transferred; redeploy to continue.")
    finally:
        release_op_lease(slug, holder)
    can_deploy = bool(can_access(new_id, "data_app_authoring", "data_app_authoring"))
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
        redeploy_required=True,
        new_owner_can_deploy=can_deploy,
    )


@router.post("/gc", response_model=GcResponse)
async def collect_idle_data_apps(
    payload: GcRequest,
    admin: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> GcResponse:
    _feature_gate()
    if not payload.dry_run and not payload.confirm:
        raise HTTPException(status_code=400, detail="gc_needs_confirmation")
    now = datetime.now(UTC)
    rows = await run_in_threadpool(_list_apps)
    emails = await run_in_threadpool(_owner_emails, rows)
    cutoff = timedelta(days=payload.idle_days)
    stale: list[tuple[dict, int]] = []
    for r in rows:
        if r.get("repo_mode") == "linked" or r.get("state") == "deploying":
            continue
        basis = _aware(r.get("last_request_at")) or _aware(r.get("last_deploy_at")) or _aware(r.get("created_at"))
        if basis is not None and now - basis >= cutoff:
            stale.append((r, (now - basis).days))
    candidates = [
        GcCandidate(
            slug=r["slug"], name=r["name"], owner_email=emails[r["owner_user_id"]], state=r["state"], idle_days=days
        )
        for r, days in sorted(stale, key=lambda item: -item[1])
    ]
    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    if not payload.dry_run:
        for candidate in candidates:
            try:
                await delete_data_app(candidate.slug, admin, conn)
                deleted.append(candidate.slug)
            except HTTPException as exc:
                failed.append({"slug": candidate.slug, "error": str(exc.detail)})
            except Exception as exc:  # noqa: BLE001
                logger.warning("admin gc: could not delete %s: %s", candidate.slug, exc)
                failed.append({"slug": candidate.slug, "error": "internal_error"})
    log_safe(
        user_id=admin["id"],
        action="data_app.gc_run",
        resource="data_app:*",
        params={
            "idle_days": payload.idle_days,
            "dry_run": payload.dry_run,
            "candidates": len(candidates),
            "deleted": deleted,
            "failed": [f["slug"] for f in failed],
        },
    )
    return GcResponse(
        dry_run=payload.dry_run, idle_days=payload.idle_days, candidates=candidates, deleted=deleted, failed=failed
    )
