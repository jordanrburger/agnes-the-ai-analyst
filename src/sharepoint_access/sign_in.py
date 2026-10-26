from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from src.sharepoint_access.membership_refresh import (
    document_access_on,
    job_summary,
    linked_entra_tenant,
    tenant_connection_ids,
)

logger = logging.getLogger(__name__)


def on_identity_bound(user_id: str, provider_type: str) -> None:
    try:
        from connectors.sharepoint.access.memberships import entra_provider_type

        if provider_type != entra_provider_type():
            return
        _refresh_if_stale(user_id)
    except Exception:
        logger.warning("sharepoint membership refresh at sign-in failed for user %s", user_id, exc_info=True)


def _refresh_if_stale(user_id: str) -> None:
    from app.worker.kinds_sharepoint_access import enqueue_users_refresh
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.audit_helpers import log_safe
    from src.repositories import sharepoint_memberships_repo
    from src.sharepoint_access.settings import FAILED_RETRY_BACKOFF, access_settings

    if not document_access_on():
        return
    tenant_id = linked_entra_tenant(user_id)
    if tenant_id is None:
        return
    connections = tenant_connection_ids(tenant_id)
    if not connections:
        return
    now = datetime.now(UTC)
    stale = sharepoint_memberships_repo().mark_due_if_stale(
        user_id,
        tenant_id,
        now - timedelta(hours=access_settings().membership_refresh_interval_hours),
        provider_type=entra_provider_type(),
        retry_failed_before=now - FAILED_RETRY_BACKOFF,
    )
    if not stale:
        return
    jobs = [job_summary(connection_id, enqueue_users_refresh(connection_id)) for connection_id in connections]
    log_safe(
        user_id=user_id,
        action="sharepoint.membership_refresh_sign_in",
        resource=f"user:{user_id}",
        params={"connections": connections, "jobs": [j["job_id"] for j in jobs]},
    )
