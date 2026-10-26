from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

SELF_REFRESH_INTERVAL_S = 60


class NoLinkedEntraIdentity(Exception):
    pass


class NoSharePointConnection(Exception):
    pass


class SelfRefreshTooSoon(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(f"retry after {retry_after_seconds}s")
        self.retry_after_seconds = retry_after_seconds


def connection_tenant(row: dict[str, Any]) -> str:
    from connectors.sharepoint.settings import SharePointSettingsError, resolve_sharepoint_settings

    try:
        return resolve_sharepoint_settings(row).tenant_id.lower()
    except SharePointSettingsError:
        return str((row.get("config") or {}).get("tenant_id") or "").lower()


def tenant_connection_ids(tenant_id: str) -> list[str]:
    from src.repositories import source_connections_repo

    return sorted(
        str(c["id"]) for c in source_connections_repo().list("sharepoint") if connection_tenant(c) == tenant_id
    )


def linked_entra_tenant(user_id: str) -> str | None:
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import user_external_identities_repo

    identity = user_external_identities_repo().get_by_user_id(user_id)
    if identity is None or identity.get("provider_type") != entra_provider_type():
        return None
    return str(identity.get("tenant_id") or "").lower() or None


def refresh_user_now(
    user_id: str, *, claim: Callable[[], Callable[[], None]] | None = None
) -> tuple[list[str], list[dict[str, Any]]]:
    from app.worker.kinds_sharepoint_access import enqueue_users_refresh
    from src.repositories import sharepoint_memberships_repo

    tenant_id = linked_entra_tenant(user_id)
    if tenant_id is None:
        raise NoLinkedEntraIdentity(user_id)
    connections = tenant_connection_ids(tenant_id)
    if not connections:
        raise NoSharePointConnection(tenant_id)
    release = claim() if claim is not None else None
    try:
        sharepoint_memberships_repo().mark_due(tenant_id, [user_id])
        jobs = [job_summary(connection_id, enqueue_users_refresh(connection_id)) for connection_id in connections]
    except Exception:
        if release is not None:
            release()
        raise
    return connections, jobs


def document_access_on() -> bool:
    from app.instance_config import feature_enabled
    from src.sharepoint_access import read_model

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        return False
    return read_model.current() == "document"


def self_refresh_available(user_id: str) -> bool:
    try:
        if not document_access_on():
            return False
        tenant_id = linked_entra_tenant(user_id)
        return tenant_id is not None and bool(tenant_connection_ids(tenant_id))
    except Exception:
        logger.warning("sharepoint self-refresh availability could not be resolved", exc_info=True)
        return False


def claim_self_refresh(user_id: str) -> Callable[[], None]:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    name = f"sp_membership_self_refresh:{user_id}"
    now = time.time()
    holder = f"{now:.6f}"
    try:
        store = coordination()
        if store.lease_acquire(name, holder, ttl_s=SELF_REFRESH_INTERVAL_S):
            return lambda: _release_lease(name, holder)
        owner = store.lease_owner(name)
    except CoordinationUnavailable:
        return _claim_in_process(user_id, time.monotonic())
    try:
        claimed_at = float(owner) if owner else now
    except ValueError:
        claimed_at = now
    raise SelfRefreshTooSoon(_retry_after(claimed_at + SELF_REFRESH_INTERVAL_S - now))


def _release_lease(name: str, holder: str) -> None:
    from app.coordination.factory import coordination

    try:
        coordination().lease_release(name, holder)
    except Exception:
        logger.warning("sharepoint self-refresh lease %s could not be released", name, exc_info=True)


_LOCAL_CLAIMS: dict[str, float] = {}
_LOCAL_CLAIMS_LOCK = threading.Lock()


def _claim_in_process(user_id: str, now: float) -> Callable[[], None]:
    with _LOCAL_CLAIMS_LOCK:
        claimed_at = _LOCAL_CLAIMS.get(user_id)
        if claimed_at is not None and now - claimed_at < SELF_REFRESH_INTERVAL_S:
            raise SelfRefreshTooSoon(_retry_after(claimed_at + SELF_REFRESH_INTERVAL_S - now))
        _LOCAL_CLAIMS[user_id] = now

    def release() -> None:
        with _LOCAL_CLAIMS_LOCK:
            if _LOCAL_CLAIMS.get(user_id) == now:
                del _LOCAL_CLAIMS[user_id]

    return release


def _retry_after(seconds: float) -> int:
    return max(1, min(SELF_REFRESH_INTERVAL_S, int(seconds + 0.999)))


def job_summary(connection_id: str, job: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "connection_id": connection_id,
        "job_id": job["id"] if job else None,
        "deduped": bool(job and job.get("deduped")),
    }
