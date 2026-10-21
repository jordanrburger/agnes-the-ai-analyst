from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from connectors.sharepoint.access.gates import content_managed_drives
from connectors.sharepoint.access.jobs import enqueue_acl_delta, enqueue_content_delta, enqueue_site_groups
from src.models.sharepoint_access import DIRECTORY_RESOURCES
from src.repositories import sharepoint_drive_sync_repo

_CONTENT_DEBOUNCE_SECONDS = 60


def partition_by_management(connection_id: str, drive_ids: list[str]) -> tuple[list[str], list[str]]:
    managed_ids = content_managed_drives(connection_id) if drive_ids else set()
    managed = [d for d in drive_ids if d in managed_ids]
    legacy = [d for d in drive_ids if d not in managed_ids]
    return managed, legacy


def _content_run_after(now: datetime, content_read_at: datetime | None) -> datetime:
    from app.api.sharepoint_webhooks import _webhook_min_interval_seconds

    earliest = now + timedelta(seconds=_CONTENT_DEBOUNCE_SECONDS)
    interval = _webhook_min_interval_seconds()
    if interval and content_read_at is not None:
        earliest = max(earliest, content_read_at + timedelta(seconds=interval))
    return earliest


def dispatch_generation(connection_id: str, drive_ids: list[str]) -> dict[str, Any]:
    repo = sharepoint_drive_sync_repo()
    now = datetime.now(UTC)
    drives: list[dict[str, Any]] = []
    for drive_id in drive_ids:
        generation = repo.request_delta(connection_id, drive_id)
        if generation is None:
            continue
        sync = repo.drive_sync(connection_id, drive_id) or {}
        acl_job = enqueue_acl_delta(connection_id, drive_id)
        content_job = enqueue_content_delta(
            connection_id, drive_id, run_after=_content_run_after(now, sync.get("content_read_at"))
        )
        site_id = sync.get("site_id")
        site_job = enqueue_site_groups(connection_id, site_id, now=now) if site_id else None
        drives.append(
            {
                "drive_id": drive_id,
                "requested_gen": generation,
                "acl_job_id": acl_job["id"] if acl_job else None,
                "content_job_id": content_job["id"] if content_job else None,
                "site_group_job_id": site_job["id"] if site_job else None,
            }
        )
    return {"drives": drives}


REAUTHORIZATION_REQUIRED = "reauthorizationRequired"
SUBSCRIPTION_REMOVED = "subscriptionRemoved"


def directory_resource(notification: dict[str, Any]) -> str | None:
    resource = notification.get("resource")
    if isinstance(resource, str):
        head = resource.strip("/").split("/", 1)[0].lower()
        if head in DIRECTORY_RESOURCES:
            return head
    data = notification.get("resourceData")
    kind = str(data.get("@odata.type") or "").lower() if isinstance(data, dict) else ""
    if kind.endswith(".group"):
        return "groups"
    if kind.endswith(".user"):
        return "users"
    return None


def is_directory_notification(notification: dict[str, Any]) -> bool:
    return directory_resource(notification) is not None or bool(notification.get("lifecycleEvent"))


def route_directory(
    connection_id: str, verified: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    handled = [n for n in verified if is_directory_notification(n)]
    rest = [n for n in verified if not is_directory_notification(n)]
    if not handled:
        return [], rest, {}
    from src.sharepoint_access.membership_refresh import document_access_on

    if not document_access_on():
        return handled, rest, {"requested": [], "ignored": "document_read_model_off"}
    from app.worker.kinds_sharepoint_access import enqueue_directory_delta
    from src.repositories import sharepoint_directory_sync_repo

    repo = sharepoint_directory_sync_repo()
    now = datetime.now(UTC)
    resources: set[str] = set()
    events: list[str] = []
    for notification in handled:
        resource = directory_resource(notification)
        event = notification.get("lifecycleEvent")
        subscription_id = notification.get("subscriptionId")
        if event and isinstance(subscription_id, str):
            resource = repo.subscription_resource(connection_id, subscription_id)
            events.append(str(event))
            if resource is not None and event == REAUTHORIZATION_REQUIRED:
                repo.request_renewal(connection_id, subscription_id, now)
            elif resource is not None and event == SUBSCRIPTION_REMOVED:
                repo.clear_subscription(connection_id, resource, subscription_id)
        if resource is not None:
            resources.add(resource)
    requested = repo.request_read(connection_id, resources, now)
    job = enqueue_directory_delta(connection_id) if requested else None
    return handled, rest, {"requested": requested, "lifecycle_events": events, "job_id": job["id"] if job else None}
