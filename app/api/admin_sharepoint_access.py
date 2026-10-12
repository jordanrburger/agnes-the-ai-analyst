from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.admin_sharepoint import _require_sharepoint_enabled, _sharepoint_connection_or_404
from app.auth.access import require_admin
from src.audit_helpers import log_safe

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


def _fresh(ts: datetime | None, max_age: timedelta) -> bool:
    return ts is not None and datetime.now(UTC) - ts <= max_age


@router.get("/connections/{connection_id}/access")
async def connection_access_status(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Document-permission status of one SharePoint connection: per drive the permission walk, ACL Sets
    by status, file bindings, ignored permission entries, redeemed organization links, site groups,
    membership snapshots, and readiness for the `document` read model."""
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from connectors.sharepoint.settings import SharePointSettingsError, resolve_sharepoint_settings
    from connectors.sharepoint.subscriptions import subscription_state
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo, sharepoint_memberships_repo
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
            "fresh": d["delta_status"] == "ok" and _fresh(d["delta_synced_at"], max_age),
            "acl_sets": acl_counts.get(d["drive_id"], {}),
            "bindings": bindings.get(d["drive_id"], {"verified": 0, "unverified": 0}),
        }
        for d in acl.drive_status(connection_id)
    ]
    try:
        tenant_id = resolve_sharepoint_settings(row).tenant_id
    except SharePointSettingsError:
        tenant_id = str(config.get("tenant_id") or "")
    files = acl.unbound_sharepoint_files(connection_collection_ids(config))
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
        "unbound_sharepoint_files": files,
        "readiness": {
            "origin_classification_pending": pending,
            "drives_walked": bool(drives) and all(d["delta_status"] == "ok" for d in drives),
            "drives_fresh": bool(drives) and all(d["fresh"] for d in drives),
            "unbound_sharepoint_files": files["unbound"],
        },
    }


@router.post("/connections/{connection_id}/access/walk", status_code=202)
async def start_permission_walk(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Start a permission walk of every drive the connection's scopes cover (one `sp-acl-walk` job per
    drive). Walks run one at a time; a drive already queued or walking is reported as deduped."""
    from app.worker.kinds_sharepoint_access import WALK_KIND, walk_idempotency_key
    from connectors.sharepoint.access.walk import access_http, drives_for_connection
    from connectors.sharepoint.settings import resolve_sharepoint_settings
    from src.repositories import jobs_repo

    row = _sharepoint_connection_or_404(connection_id)
    settings = resolve_sharepoint_settings(row)
    async with access_http(settings) as http:
        drives, empty_sites = await drives_for_connection(http, row.get("config") or {})
    jobs = []
    for drive_id in drives:
        job = jobs_repo().enqueue(
            WALK_KIND,
            {"connection_id": connection_id, "drive_id": drive_id},
            idempotency_key=walk_idempotency_key(connection_id, drive_id),
        )
        jobs.append({"drive_id": drive_id, "job_id": job["id"], "deduped": bool(job.get("deduped"))})
    log_safe(
        user_id=user["id"],
        action="sharepoint.access_walk_requested",
        resource=f"connection:{connection_id}",
        params={"drives": drives, "sites_without_drives": empty_sites},
    )
    return {"jobs": jobs, "sites_without_drives": empty_sites}


@router.post("/connections/{connection_id}/access/membership-refresh", status_code=202)
async def refresh_memberships_now(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Refresh the connection's site-group snapshots and every due user's membership snapshot now,
    once, without waiting for the next run of the refresh chain."""
    from app.worker.kinds_sharepoint_access import enqueue_membership_refresh

    _sharepoint_connection_or_404(connection_id)
    job = enqueue_membership_refresh(connection_id, once=True)
    log_safe(
        user_id=user["id"],
        action="sharepoint.membership_refresh_requested",
        resource=f"connection:{connection_id}",
        params={},
    )
    return {"job_id": job["id"] if job else None, "deduped": bool(job and job.get("deduped"))}


@router.post("/connections/{connection_id}/access/acl-refresh", status_code=202)
async def refresh_permissions_now(connection_id: str, user: dict = Depends(require_admin)) -> dict[str, Any]:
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


@router.get("/connections/{connection_id}/webhook/secret")
async def webhook_secret_status(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Whether a Graph change-notification secret is set for the connection and whether it lives in the
    vault. The value is never returned."""
    from connectors.sharepoint.webhook_secret import secret_status

    _sharepoint_connection_or_404(connection_id)
    return secret_status(connection_id)


@router.delete("/connections/{connection_id}/webhook/secret", status_code=204)
async def remove_webhook_secret(connection_id: str, user: dict = Depends(require_admin)) -> Response:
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


@router.post("/connections/{connection_id}/access/consent-check")
async def check_consent(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Live, read-only probes of the permissions the document model needs: Graph content read and
    `/permissions` on one drive, Graph directory read of one linked user, and SharePoint REST site groups.
    Nothing is stored."""
    from connectors.sharepoint.access.walk import access_http, drive_site, drives_for_connection
    from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
    from connectors.sharepoint.settings import resolve_sharepoint_settings
    from connectors.sharepoint.sp_rest import SpRest
    from src.repositories import sharepoint_acl_repo

    row = _sharepoint_connection_or_404(connection_id)

    settings = resolve_sharepoint_settings(row)
    checks: list[dict[str, Any]] = []
    async with access_http(settings) as http:
        known = [d["drive_id"] for d in sharepoint_acl_repo().drive_status(connection_id)]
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
        user_oid = _a_linked_object_id(settings.tenant_id)
        if user_oid:
            checks.append(
                await _probe(
                    "graph_directory_read",
                    http.get_json(f"{GRAPH_BASE}/users/{quote(user_oid)}/transitiveMemberOf?$select=id&$top=1"),
                )
            )
        else:
            checks.append({"check": "graph_directory_read", "ok": None, "status": None, "detail": "no linked user"})
        try:
            site = await drive_site(http, drives[0])
            checks.append(await _probe("sharepoint_rest_site_groups", SpRest(http, site.site_url).site_groups()))
        except (SharePointGraphError, LookupError) as exc:
            checks.append({"check": "sharepoint_rest_site_groups", "ok": False, "status": None, "detail": str(exc)})
    return {"connection_id": connection_id, "drive_id": drives[0], "checks": checks}


def _a_linked_object_id(tenant_id: str) -> str | None:
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import sharepoint_memberships_repo

    return sharepoint_memberships_repo().a_linked_object_id(tenant_id, provider_type=entra_provider_type())
