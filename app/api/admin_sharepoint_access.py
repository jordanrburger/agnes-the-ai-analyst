from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.admin_sharepoint import _require_sharepoint_enabled, _sharepoint_connection_or_404
from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.sharepoint_access.membership_refresh import connection_tenant

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/sharepoint",
    tags=["admin"],
    dependencies=[Depends(_require_sharepoint_enabled)],
)


_FRESHNESS_FIELDS = (
    "requested_gen",
    "completed_gen",
    "content_completed_gen",
    "acl_read_at",
    "content_synced_at",
    "content_read_at",
    "acl_gap_since",
    "reconciled_at",
)


class FullPermissionRefresh(BaseModel):
    finished_at: datetime
    path_sets: int
    path_seconds: float
    permission_reads: int
    ancestor_folders: int


class AccessDriveStatus(BaseModel):
    drive_id: str
    site_id: str
    web_url: str
    delta_status: str
    delta_synced_at: datetime | None
    walk_state: Literal["never", "running", "failed", "ok"]
    walk_started_at: datetime | None
    walk_finished_at: datetime | None
    walk_error: str | None
    walk_stats: dict[str, Any] | None
    binding_version: int
    requested_gen: int | None
    completed_gen: int | None
    content_completed_gen: int | None
    acl_read_at: datetime | None
    content_synced_at: datetime | None
    content_read_at: datetime | None
    acl_gap_since: datetime | None
    reconciled_at: datetime | None
    managed: bool
    last_full_refresh: FullPermissionRefresh | None
    fresh: bool
    acl_sets: dict[str, int]
    bindings: dict[str, int]


class AccessEntryCounts(BaseModel):
    ignored_entries: dict[str, dict[str, int]]
    hidden_membership_entries: int
    ignored_total: int
    redeemed_link_items: int
    redeemed_link_files: int
    redeemed_link_redeemers: int


class AccessSitePolicy(BaseModel):
    site_id: str
    web_url: str
    status: str
    fetched_at: datetime | None
    role_definitions_status: str | None
    levels_without_open_items: list[str] | None


class AccessUnboundFiles(BaseModel):
    unbound: int
    unanchored: int


class AccessReadiness(BaseModel):
    origin_classification_pending: int
    drives_walked: bool
    drives_fresh: bool
    unbound_sharepoint_files: int
    files_not_ready: int


class AccessNotWalkedScope(BaseModel):
    kind: str
    id: str


class AccessSubscription(BaseModel):
    drive_id: str
    expires_at: str | None
    security: bool


class MembershipTrackingResource(BaseModel):
    resource: Literal["groups", "users"]
    state: Literal["live", "delayed", "off"]
    last_ok_at: datetime | None
    last_error: str | None
    consent_denied_until: datetime | None


class MembershipTrackingSubscription(BaseModel):
    resource: Literal["groups", "users"]
    expires_at: datetime | None


class MembershipChangeTracking(BaseModel):
    state: Literal["live", "delayed", "off"]
    last_ok_at: datetime | None
    resources: list[MembershipTrackingResource]
    subscriptions: list[MembershipTrackingSubscription]


class ConnectionAccessStatus(BaseModel):
    connection_id: str
    max_age_hours: int
    drives: list[AccessDriveStatus]
    subscriptions: list[AccessSubscription]
    entries: AccessEntryCounts
    site_groups: dict[str, int]
    sites: list[AccessSitePolicy]
    membership_snapshots: dict[str, int]
    membership_change_tracking: MembershipChangeTracking | None
    unbound_sharepoint_files: AccessUnboundFiles
    not_walked_scopes: list[AccessNotWalkedScope]
    readiness: AccessReadiness


class PermissionWalkJob(BaseModel):
    drive_id: str
    job_id: str
    deduped: bool


class PermissionWalkStarted(BaseModel):
    jobs: list[PermissionWalkJob]
    sites_without_drives: list[str]


class ScopeLoadRequest(BaseModel):
    scope_id: str


class ScopeLoadStarted(BaseModel):
    status: Literal["started", "drive_already_managed"]
    drive_id: str
    job_id: str | None
    deduped: bool


class MembershipRefreshStarted(BaseModel):
    job_id: str | None
    deduped: bool


class UserMembershipRefreshJob(BaseModel):
    connection_id: str
    job_id: str | None
    deduped: bool


class UserMembershipRefreshStarted(BaseModel):
    user_id: str
    jobs: list[UserMembershipRefreshJob]


class PermissionRefreshJob(BaseModel):
    drive_id: str
    job_id: str | None
    deduped: bool


class PermissionRefreshStarted(BaseModel):
    jobs: list[PermissionRefreshJob]


class WebhookSecretStatus(BaseModel):
    has_secret: bool
    in_vault: bool


class ConsentCheckResult(BaseModel):
    check: str
    ok: bool | None
    status: int | None
    detail: str | None


class ConsentCheckReport(BaseModel):
    connection_id: str
    drive_id: str
    checks: list[ConsentCheckResult]


def _fresh(ts: datetime | None, max_age: timedelta) -> bool:
    return ts is not None and datetime.now(UTC) - ts <= max_age


@router.get("/connections/{connection_id}/access", response_model=ConnectionAccessStatus)
def connection_access_status(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Document-permission status of one SharePoint connection: per drive the permission walk, ACL Sets
    by status, file bindings, ignored permission entries, redeemed organization links, site groups,
    membership snapshots, Membership Change Tracking (`null` unless the `document` read model is on), and
    readiness for the `document` read model."""
    from connectors.sharepoint.access.jobs import last_full_refresh
    from connectors.sharepoint.drive_paths import connection_collection_ids, scope_drives_and_sites
    from connectors.sharepoint.subscriptions import subscription_state
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo, sharepoint_memberships_repo
    from src.sharepoint_access import membership_tracking
    from src.sharepoint_access.origin import classification_pending
    from src.sharepoint_access.settings import access_settings

    row = _sharepoint_connection_or_404(connection_id)
    config = row.get("config") or {}
    settings = access_settings()
    max_age = timedelta(hours=settings.max_age_hours)
    acl = sharepoint_acl_repo()
    members = sharepoint_memberships_repo()
    acl_counts = acl.acl_counts(connection_id)
    bindings = acl.binding_counts(connection_id)
    managed = {m["drive_id"]: m for m in sharepoint_drive_sync_repo().managed_drives(connection_id)}
    drives = [
        {
            **d,
            **{k: managed.get(d["drive_id"], {}).get(k) for k in _FRESHNESS_FIELDS},
            "managed": d["drive_id"] in managed,
            "last_full_refresh": last_full_refresh(connection_id, d["drive_id"]) if d["drive_id"] in managed else None,
            "fresh": _fresh(d["delta_synced_at"], max_age),
            "acl_sets": acl_counts.get(d["drive_id"], {}),
            "bindings": bindings.get(d["drive_id"], {"verified": 0, "unverified": 0}),
        }
        for d in acl.drive_status(connection_id)
    ]
    scope_drives, scope_sites = scope_drives_and_sites(config)
    not_walked = [
        {"kind": "drive", "id": drive_id}
        for drive_id in scope_drives
        if drive_id not in {d["drive_id"] for d in drives}
    ] + [{"kind": "site", "id": site_id} for site_id in scope_sites if site_id not in {d["site_id"] for d in drives}]
    tenant_id = connection_tenant(row)
    collections = connection_collection_ids(config)
    files = acl.unbound_sharepoint_files(collections)
    not_ready = acl.files_not_ready(collections, datetime.now(UTC) - max_age)
    pending = classification_pending()
    return {
        "connection_id": connection_id,
        "max_age_hours": settings.max_age_hours,
        "drives": drives,
        "subscriptions": [
            {"drive_id": r["drive_id"], "expires_at": r["expires_at"], "security": bool(r.get("security"))}
            for r in subscription_state(row)
        ],
        "entries": acl.exclusion_counts(connection_id),
        "site_groups": members.site_group_status(connection_id),
        "sites": members.site_policies(connection_id),
        "membership_snapshots": members.snapshot_counts(tenant_id, datetime.now(UTC) - max_age) if tenant_id else {},
        "membership_change_tracking": membership_tracking.status(connection_id, datetime.now(UTC)),
        "unbound_sharepoint_files": files,
        "not_walked_scopes": not_walked,
        "readiness": {
            "origin_classification_pending": pending,
            "drives_walked": bool(drives) and not not_walked and all(d["delta_synced_at"] is not None for d in drives),
            "drives_fresh": bool(drives) and all(d["fresh"] for d in drives),
            "unbound_sharepoint_files": files["unbound"],
            "files_not_ready": not_ready,
        },
    }


@router.post("/connections/{connection_id}/access/walk", status_code=202, response_model=PermissionWalkStarted)
async def start_permission_walk(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Start a permission walk of every drive the connection's scopes cover (one `sp-acl-walk` job per
    drive). Walks run one at a time; a drive already queued or walking is reported as deduped."""
    from connectors.sharepoint.access.walk import access_http, drives_for_connection

    row, settings = await run_in_threadpool(_connection_and_settings, connection_id)
    async with access_http(settings) as http:
        drives, empty_sites = await drives_for_connection(http, row.get("config") or {})
    jobs = await run_in_threadpool(_enqueue_walks, connection_id, drives)
    await run_in_threadpool(
        log_safe,
        user_id=user["id"],
        action="sharepoint.access_walk_requested",
        resource=f"connection:{connection_id}",
        params={"drives": drives, "sites_without_drives": empty_sites},
    )
    return {"jobs": jobs, "sites_without_drives": empty_sites}


@router.post("/connections/{connection_id}/scopes/load", status_code=202, response_model=ScopeLoadStarted)
def load_scope(
    connection_id: str, body: ScopeLoadRequest, response: Response, user: dict = Depends(require_admin)
) -> dict[str, Any]:
    """Start the first load of one scope on a drive the connection has never walked: a permission walk of
    that drive alone, after which the content delta lists the drive once and ingests what the connection's
    scopes on it cover. No crawl of the connection runs. `status=drive_already_managed` (HTTP 200, nothing
    queued) when the drive is already walked. `404 scope_not_found`, `409 not_document_mode`,
    `409 walk_in_progress` (a permission walk of the drive was started without a first load),
    `422 site_scope` or `422 no_drive`."""
    from connectors.sharepoint.scope_load import ScopeLoadRefused, request_scope_load

    row = _sharepoint_connection_or_404(connection_id)
    try:
        outcome = request_scope_load(row, body.scope_id)
    except ScopeLoadRefused as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.error}) from exc
    if outcome["job_id"] is None:
        response.status_code = 200
    log_safe(
        user_id=user["id"],
        action="sharepoint.scope_load_requested",
        resource=f"connection:{connection_id}",
        params={"scope_id": body.scope_id, "drive_id": outcome["drive_id"], "status": outcome["status"]},
    )
    return outcome


@router.post(
    "/connections/{connection_id}/access/membership-refresh", status_code=202, response_model=MembershipRefreshStarted
)
def refresh_memberships_now(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Refresh the connection's site-group snapshots now, and mark the membership snapshot of every linked
    user of the connection's tenant due now, so each is refreshed at once instead of on its schedule."""
    from app.worker.kinds_sharepoint_access import enqueue_membership_refresh
    from src.repositories import sharepoint_memberships_repo

    row = _sharepoint_connection_or_404(connection_id)
    tenant_id = connection_tenant(row)
    marked = sharepoint_memberships_repo().mark_due(tenant_id) if tenant_id else 0
    job = enqueue_membership_refresh(connection_id, once=True)
    log_safe(
        user_id=user["id"],
        action="sharepoint.membership_refresh_requested",
        resource=f"connection:{connection_id}",
        params={"scope": "connection", "marked": marked},
    )
    return {"job_id": job["id"] if job else None, "deduped": bool(job and job.get("deduped"))}


@router.post("/users/{user_id}/membership-refresh", status_code=202, response_model=UserMembershipRefreshStarted)
def refresh_user_membership_now(user_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Refresh one user's membership snapshot now: mark it due and start the users refresh of every SharePoint
    connection in the tenant of the user's linked Entra identity. `409 no_linked_entra_identity` when the user
    has none, `409 no_sharepoint_connection_for_tenant` when no SharePoint connection reads that tenant."""
    from src.repositories import users_repo
    from src.sharepoint_access.membership_refresh import (
        NoLinkedEntraIdentity,
        NoSharePointConnection,
        refresh_user_now,
    )

    if users_repo().get_by_id(user_id) is None:
        raise HTTPException(status_code=404, detail="user_not_found")
    try:
        connections, jobs = refresh_user_now(user_id)
    except NoLinkedEntraIdentity:
        raise HTTPException(status_code=409, detail={"error": "no_linked_entra_identity"}) from None
    except NoSharePointConnection:
        raise HTTPException(status_code=409, detail={"error": "no_sharepoint_connection_for_tenant"}) from None
    log_safe(
        user_id=user["id"],
        action="sharepoint.membership_refresh_requested",
        resource=f"user:{user_id}",
        params={"scope": "user", "connections": connections},
    )
    return {"user_id": user_id, "jobs": jobs}


@router.post(
    "/connections/{connection_id}/access/acl-refresh", status_code=202, response_model=PermissionRefreshStarted
)
def refresh_permissions_now(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Re-read the permissions of every ACL Set of every managed drive of the connection now (one
    `sp-acl-refresh` job per drive, all sets, not only the ones due). A drive already queued is reported
    as deduped."""
    from connectors.sharepoint.access.jobs import enqueue_acl_refresh
    from src.repositories import sharepoint_drive_sync_repo

    _sharepoint_connection_or_404(connection_id)
    drives = [d["drive_id"] for d in sharepoint_drive_sync_repo().managed_drives(connection_id)]
    jobs = []
    for drive_id in drives:
        job = enqueue_acl_refresh(connection_id, drive_id, all_sets=True)
        jobs.append(
            {"drive_id": drive_id, "job_id": job["id"] if job else None, "deduped": bool(job and job.get("deduped"))}
        )
    log_safe(
        user_id=user["id"],
        action="sharepoint.acl_refresh_requested",
        resource=f"connection:{connection_id}",
        params={"drives": drives},
    )
    return {"jobs": jobs}


@router.get("/connections/{connection_id}/webhook/secret", response_model=WebhookSecretStatus)
def webhook_secret_status(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Whether a Graph change-notification secret is set for the connection and whether it lives in the
    vault. The value is never returned."""
    from connectors.sharepoint.webhook_secret import secret_status

    _sharepoint_connection_or_404(connection_id)
    return secret_status(connection_id)


@router.delete("/connections/{connection_id}/webhook/secret", status_code=204)
def remove_webhook_secret(connection_id: str, user: dict = Depends(require_admin)) -> Response:
    """Delete the connection's Graph change-notification secret (vault row and any legacy config copy).
    Notifications are dropped until a new secret is rotated in and the subscriptions are ensured again."""
    from connectors.sharepoint.webhook_secret import delete_webhook_secret

    _sharepoint_connection_or_404(connection_id)
    delete_webhook_secret(connection_id)
    log_safe(
        user_id=user["id"],
        action="sharepoint_connection.webhook_secret_delete",
        resource=f"source_connection:{connection_id}",
    )
    return Response(status_code=204)


async def _probe(name: str, call: Any) -> dict[str, Any]:
    from connectors.sharepoint.graph_client import SharePointGraphError

    try:
        await call
    except SharePointGraphError as exc:
        return {"check": name, "ok": False, "status": exc.status_code, "detail": str(exc)}
    return {"check": name, "ok": True, "status": 200, "detail": None}


@router.post("/connections/{connection_id}/access/consent-check", response_model=ConsentCheckReport)
async def check_consent(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Live probes, read-only against Graph and SharePoint, of the permissions the document model needs: Graph content read and
    `/permissions` on one drive, Graph directory read of one linked user, the Graph group and user delta
    feeds Membership Change Tracking reads, and SharePoint REST site groups. A delta feed that answers ends
    that feed's consent backoff, so Membership Change Tracking reads it at once instead of after the backoff."""
    from connectors.sharepoint.access.walk import access_http, drive_site, drives_for_connection
    from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
    from connectors.sharepoint.sp_rest import SpRest
    from src.sharepoint_access import membership_tracking

    row, settings = await run_in_threadpool(_connection_and_settings, connection_id)
    known = await run_in_threadpool(_known_drives, connection_id)
    user_oid = await run_in_threadpool(_a_linked_object_id, settings.tenant_id)
    checks: list[dict[str, Any]] = []
    async with access_http(settings) as http:
        drives = known or (await drives_for_connection(http, row.get("config") or {}))[0]
        if not drives:
            raise HTTPException(status_code=409, detail={"error": "no_drive_found"})
        drive = quote(drives[0], safe="!")
        checks.append(
            await _probe("graph_content_read", http.get_json(f"{GRAPH_BASE}/drives/{drive}/root/children?$top=1"))
        )
        checks.append(
            await _probe("graph_permissions_read", http.get_json(f"{GRAPH_BASE}/drives/{drive}/root/permissions"))
        )
        if user_oid:
            checks.append(
                await _probe(
                    "graph_directory_read",
                    http.get_json(f"{GRAPH_BASE}/users/{quote(user_oid)}/transitiveMemberOf?$select=id&$top=1"),
                )
            )
        else:
            checks.append({"check": "graph_directory_read", "ok": None, "status": None, "detail": "no linked user"})
        delta_granted: list[str] = []
        for name, resource in (("graph_group_delta", "groups"), ("graph_user_delta", "users")):
            latest = {"$select": "id", "$deltatoken": "latest"}
            checks.append(await _probe(name, http.get_json(f"{GRAPH_BASE}/{resource}/delta", params=latest)))
            if checks[-1]["ok"]:
                delta_granted.append(resource)
        try:
            site = await drive_site(http, drives[0])
            checks.append(await _probe("sharepoint_rest_site_groups", SpRest(http, site.site_url).site_groups()))
        except (SharePointGraphError, LookupError) as exc:
            checks.append({"check": "sharepoint_rest_site_groups", "ok": False, "status": None, "detail": str(exc)})
    await run_in_threadpool(membership_tracking.consent_confirmed, connection_id, delta_granted, datetime.now(UTC))
    return {"connection_id": connection_id, "drive_id": drives[0], "checks": checks}


def _a_linked_object_id(tenant_id: str) -> str | None:
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import sharepoint_memberships_repo

    return sharepoint_memberships_repo().a_linked_object_id(tenant_id, provider_type=entra_provider_type())


def _connection_and_settings(connection_id: str) -> tuple[dict[str, Any], Any]:
    from connectors.sharepoint.settings import SharePointSettingsError, resolve_sharepoint_settings

    row = _sharepoint_connection_or_404(connection_id)
    try:
        return row, resolve_sharepoint_settings(row)
    except SharePointSettingsError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "sharepoint_cert_unresolved",
                "message": "This connection's tenant ID, client ID or credential is not set up yet.",
            },
        ) from exc


def _enqueue_walks(connection_id: str, drives: list[str]) -> list[dict[str, Any]]:
    from app.worker.kinds_sharepoint_access import WALK_KIND, walk_idempotency_key
    from src.repositories import jobs_repo

    jobs = []
    for drive_id in drives:
        job = jobs_repo().enqueue(
            WALK_KIND,
            {"connection_id": connection_id, "drive_id": drive_id},
            idempotency_key=walk_idempotency_key(connection_id, drive_id),
        )
        jobs.append({"drive_id": drive_id, "job_id": job["id"], "deduped": bool(job.get("deduped"))})
    return jobs


def _known_drives(connection_id: str) -> list[str]:
    from src.repositories import sharepoint_acl_repo

    return [d["drive_id"] for d in sharepoint_acl_repo().drive_status(connection_id)]
