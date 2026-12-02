from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.graph_subscriptions import (
    SubscriptionError,
    client_state_fingerprint,
    graph_expiry,
    needs_renewal,
    parse_iso,
    receiver_url,
    require_receiver_enabled,
    resolve_notification_base_url,
    returned_expiry,
)
from connectors.sharepoint.webhook_secret import webhook_secret
from src.models.sharepoint_access import DIRECTORY_RESOURCES

logger = logging.getLogger(__name__)

CHANGE_TYPES = "updated,deleted"
SUBSCRIPTIONS_URL = f"{GRAPH_BASE}/subscriptions"
GONE_STATUS = (404, 410)


def resource_path(resource: str) -> str:
    return f"/{resource}"


def _same_resource(value: Any, resource: str) -> bool:
    return isinstance(value, str) and value.strip("/").lower() == resource


def _consent_denied(row: dict[str, Any], now: datetime) -> bool:
    until = row.get("consent_denied_until")
    return until is not None and until > now


class _Subscriptions:
    def __init__(self, http: AccessHttp, repo: Any, connection_id: str, secret: str, now: datetime) -> None:
        self._http = http
        self._repo = repo
        self._connection_id = connection_id
        self._secret = secret
        self._fingerprint = client_state_fingerprint(secret)
        self._now = now
        self._url: str | None = None
        self._orphans_checked = False

    def _notification_url(self) -> str:
        if self._url is None:
            self._url = receiver_url(self._connection_id, base_url=resolve_notification_base_url())
        return self._url

    async def ensure(self, resource: str, row: dict[str, Any]) -> str:
        subscription_id = row.get("subscription_id")
        if subscription_id and row.get("client_state_fp") != self._fingerprint:
            await self._delete(str(subscription_id))
            self._repo.clear_subscription(self._connection_id, resource, str(subscription_id))
            subscription_id = None
        if subscription_id and not needs_renewal(row.get("subscription_expires_at"), self._now):
            return "unchanged"
        if subscription_id and await self._renew(resource, str(subscription_id)):
            return "renewed"
        return await self._create(resource)

    async def _renew(self, resource: str, subscription_id: str) -> bool:
        expiration = graph_expiry(self._now)
        resp = await self._http.request(
            "PATCH", f"{SUBSCRIPTIONS_URL}/{quote(subscription_id)}", json={"expirationDateTime": expiration}
        )
        if resp.status_code in GONE_STATUS:
            self._repo.clear_subscription(self._connection_id, resource, subscription_id)
            return False
        if resp.status_code != 200:
            raise SharePointGraphError(
                f"renewing the {resource} subscription failed: HTTP {resp.status_code}", status_code=resp.status_code
            )
        self._store(resource, subscription_id, returned_expiry(resp.json(), expiration))
        return True

    async def _create(self, resource: str) -> str:
        url = self._notification_url()
        await self._delete_orphans(url)
        expiration = graph_expiry(self._now)
        resp = await self._http.request(
            "POST",
            SUBSCRIPTIONS_URL,
            json={
                "changeType": CHANGE_TYPES,
                "notificationUrl": url,
                "lifecycleNotificationUrl": url,
                "resource": resource_path(resource),
                "expirationDateTime": expiration,
                "clientState": self._secret,
            },
        )
        if resp.status_code != 201:
            raise SharePointGraphError(
                f"creating the {resource} subscription failed: HTTP {resp.status_code}", status_code=resp.status_code
            )
        body = resp.json()
        subscription_id = body.get("id")
        if not isinstance(subscription_id, str) or not subscription_id:
            raise SharePointGraphError(f"the {resource} subscription was created without an id", status_code=None)
        self._store(resource, subscription_id, returned_expiry(body, expiration))
        return "created"

    def _store(self, resource: str, subscription_id: str, expires_at: str) -> None:
        self._repo.store_subscription(
            self._connection_id,
            resource,
            subscription_id=subscription_id,
            expires_at=parse_iso(expires_at) or self._now,
            client_state_fp=self._fingerprint,
        )

    async def _delete_orphans(self, url: str) -> None:
        if self._orphans_checked:
            return
        known = {
            str(r["subscription_id"]) for r in self._repo.rows(self._connection_id).values() if r.get("subscription_id")
        }
        self._orphans_checked = True
        try:
            listed = await self._http.get_all(SUBSCRIPTIONS_URL)
        except SharePointGraphError as exc:
            logger.warning(
                "sharepoint subscriptions of connection %s could not be listed: %s", self._connection_id, exc
            )
            return
        for subscription in listed:
            subscription_id = str(subscription.get("id") or "")
            if (
                subscription_id
                and subscription_id not in known
                and subscription.get("notificationUrl") == url
                and any(_same_resource(subscription.get("resource"), r) for r in DIRECTORY_RESOURCES)
            ):
                logger.info("sharepoint directory subscription %s is an orphan; deleting it", subscription_id)
                try:
                    await self._delete(subscription_id)
                except SharePointGraphError as exc:
                    logger.warning("sharepoint orphan subscription %s was not deleted: %s", subscription_id, exc)

    async def _delete(self, subscription_id: str) -> None:
        await delete_subscription(self._http, subscription_id)


async def delete_subscription(http: AccessHttp, subscription_id: str) -> None:
    resp = await http.request("DELETE", f"{SUBSCRIPTIONS_URL}/{quote(subscription_id)}")
    if resp.status_code not in (200, 204, *GONE_STATUS):
        raise SharePointGraphError(
            f"deleting subscription {subscription_id} failed: HTTP {resp.status_code}", status_code=resp.status_code
        )


async def ensure_directory_subscriptions(http: AccessHttp, connection_id: str, now: datetime) -> dict[str, str]:
    from src.repositories import sharepoint_directory_sync_repo

    secret = webhook_secret(connection_id)
    if not secret:
        return {"skipped": "webhook_secret_missing"}
    try:
        require_receiver_enabled()
        resolve_notification_base_url()
    except SubscriptionError as exc:
        return {"skipped": exc.error}
    repo = sharepoint_directory_sync_repo()
    subscriptions = _Subscriptions(http, repo, connection_id, secret, now)
    outcome: dict[str, str] = {}
    for resource, row in sorted(repo.rows(connection_id).items()):
        if _consent_denied(row, now):
            outcome[resource] = "consent_denied"
            continue
        try:
            outcome[resource] = await subscriptions.ensure(resource, row)
        except SharePointGraphError as exc:
            logger.warning(
                "sharepoint directory subscription on %s failed for connection %s: %s", resource, connection_id, exc
            )
            outcome[resource] = "failed"
    return outcome


async def remove_directory_subscription(http: AccessHttp, subscription_id: str) -> bool:
    try:
        await delete_subscription(http, subscription_id)
    except SharePointGraphError as exc:
        logger.warning("sharepoint directory subscription %s was not deleted: %s", subscription_id, exc)
        return False
    return True


async def remove_directory_subscriptions(http: AccessHttp, connection_id: str) -> dict[str, str]:
    from src.repositories import sharepoint_directory_sync_repo

    repo = sharepoint_directory_sync_repo()
    outcome: dict[str, str] = {}
    for resource, row in sorted(repo.rows(connection_id).items()):
        subscription_id = row.get("subscription_id")
        if not subscription_id:
            continue
        if not await remove_directory_subscription(http, str(subscription_id)):
            outcome[resource] = "failed"
            continue
        repo.clear_subscription(connection_id, resource, str(subscription_id))
        outcome[resource] = "removed"
    return outcome


def remove_for_connection(connection: dict[str, Any]) -> dict[str, str]:
    import asyncio

    from connectors.sharepoint.access.walk import access_http
    from connectors.sharepoint.settings import resolve_sharepoint_settings

    async def run() -> dict[str, str]:
        async with access_http(resolve_sharepoint_settings(connection)) as http:
            return await remove_directory_subscriptions(http, str(connection["id"]))

    return asyncio.run(run())
