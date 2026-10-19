from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from src.models.sharepoint_access import DIRECTORY_RESOURCES

logger = logging.getLogger(__name__)

TrackingState = Literal["live", "off"]


def tracking_state(row: dict[str, Any], now: datetime) -> TrackingState:
    until = row.get("consent_denied_until")
    return "off" if until is not None and until > now else "live"


def connection_state(rows: dict[str, dict[str, Any]], now: datetime) -> TrackingState:
    return "off" if any(tracking_state(row, now) == "off" for row in rows.values()) else "live"


def tick(connection_ids: list[str], now: datetime) -> dict[str, list[str]]:
    from app.worker.kinds_sharepoint_access import enqueue_directory_delta
    from src.repositories import sharepoint_directory_sync_repo

    repo = sharepoint_directory_sync_repo()
    reads: dict[str, list[str]] = {}
    for connection_id in connection_ids:
        try:
            behind = repo.request_reads(connection_id, now)
            if behind:
                enqueue_directory_delta(connection_id)
                reads[connection_id] = behind
            _requeue_pending_requests(connection_id, now)
        except Exception:
            logger.exception("sharepoint membership change tracking tick failed for connection %s", connection_id)
    return reads


def stand_down() -> dict[str, dict[str, str]]:
    from connectors.sharepoint.directory_subscriptions import remove_for_connection
    from src.repositories import sharepoint_directory_sync_repo, source_connections_repo, use_pg

    if not use_pg():
        return {}
    removed: dict[str, dict[str, str]] = {}
    for connection_id in sharepoint_directory_sync_repo().connections_with_subscriptions():
        connection = source_connections_repo().get(connection_id)
        if connection is None:
            continue
        try:
            removed[connection_id] = remove_for_connection(connection)
        except Exception:
            logger.exception("sharepoint directory subscriptions of connection %s were not removed", connection_id)
    return removed


def _requeue_pending_requests(connection_id: str, now: datetime) -> None:
    from app.worker.kinds_sharepoint_access import enqueue_users_refresh
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import sharepoint_memberships_repo, source_connections_repo
    from src.sharepoint_access.membership_refresh import connection_tenant
    from src.sharepoint_access.settings import REQUESTED_RETRY_BACKOFF

    row = source_connections_repo().get(connection_id)
    tenant_id = connection_tenant(row) if row else ""
    if not tenant_id:
        return
    due = sharepoint_memberships_repo().next_request_due_at(
        tenant_id, provider_type=entra_provider_type(), retry_requested_before=now - REQUESTED_RETRY_BACKOFF
    )
    if due is not None:
        enqueue_users_refresh(connection_id, run_after=max(due, now))


def status(connection_id: str, now: datetime) -> dict[str, Any] | None:
    from src.repositories import sharepoint_directory_sync_repo
    from src.sharepoint_access.membership_refresh import document_access_on

    if not document_access_on():
        return None
    rows = sharepoint_directory_sync_repo().rows(connection_id)
    last_ok = [rows.get(r, {}).get("last_ok_at") for r in DIRECTORY_RESOURCES]
    return {
        "state": connection_state(rows, now),
        "last_ok_at": None if None in last_ok else min(t for t in last_ok if t is not None),
        "resources": [
            {
                "resource": resource,
                "state": tracking_state(rows.get(resource, {}), now),
                "last_ok_at": rows.get(resource, {}).get("last_ok_at"),
                "last_error": rows.get(resource, {}).get("last_error"),
                "consent_denied_until": rows.get(resource, {}).get("consent_denied_until"),
            }
            for resource in DIRECTORY_RESOURCES
        ],
        "subscriptions": [
            {"resource": resource, "expires_at": rows[resource].get("subscription_expires_at")}
            for resource in DIRECTORY_RESOURCES
            if rows.get(resource, {}).get("subscription_id")
        ],
    }


def connections_needing_attention(now: datetime) -> int | None:
    from src.repositories import sharepoint_directory_sync_repo, use_pg
    from src.sharepoint_access.membership_refresh import document_access_on

    if not use_pg() or not document_access_on():
        return None
    return len(
        {
            str(row["connection_id"])
            for row in sharepoint_directory_sync_repo().all_rows()
            if tracking_state(row, now) != "live"
        }
    )
