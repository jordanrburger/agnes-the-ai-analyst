from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

from connectors.sharepoint.access.delta_feed import DeltaBudgetSpent, check_feed_link, iter_delta_pages, latest_cursor
from connectors.sharepoint.access.drive_sync import next_round
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.walk import access_http, load_connection
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.models.sharepoint_access import DIRECTORY_RESOURCES, PrincipalKind
from src.sharepoint_access.store_types import Principal

logger = logging.getLogger(__name__)

DELTA_URLS = {"groups": f"{GRAPH_BASE}/groups/delta", "users": f"{GRAPH_BASE}/users/delta"}
DELTA_SELECT = {"groups": "members,owners", "users": "accountEnabled,userType"}
REPLICATION_DELAY = timedelta(seconds=30)
CONSENT_BACKOFF = timedelta(hours=1)
DIRECTORY_BUDGET_S = 30.0
USER_TYPE = "#microsoft.graph.user"
GROUP_TYPE = "#microsoft.graph.group"
GROUP_GONE_STATUS = (400, 404)


@dataclass
class DirectoryPagePlan:
    users: set[str] = field(default_factory=set)
    expand: set[str] = field(default_factory=set)
    removed_groups: set[str] = field(default_factory=set)
    changed_groups: set[str] = field(default_factory=set)


def plan_directory_page(resource: str, rows: list[dict[str, Any]]) -> DirectoryPagePlan:
    plan = DirectoryPagePlan()
    for row in rows:
        object_id = str(row.get("id") or "").lower()
        if not object_id:
            continue
        if resource == "users":
            plan.users.add(object_id)
            continue
        if "@removed" in row:
            plan.removed_groups.add(object_id)
            continue
        entries = [*(row.get("members@delta") or []), *(row.get("owners@delta") or [])]
        if not entries:
            plan.changed_groups.add(object_id)
            continue
        for entry in entries:
            entry_id = str(entry.get("id") or "").lower()
            kind = entry.get("@odata.type")
            if not entry_id:
                continue
            if kind in (USER_TYPE, None):
                plan.users.add(entry_id)
            if kind in (GROUP_TYPE, None):
                plan.expand.add(entry_id)
    return plan


def _group_principals(group_ids: set[str]) -> list[Principal]:
    return [
        Principal(kind.value, group_id)
        for group_id in sorted(group_ids)
        for kind in (PrincipalKind.ENTRA_GROUP, PrincipalKind.M365_GROUP_OWNERS)
    ]


async def _group_user_ids(http: AccessHttp, group_id: str, relation: str) -> set[str]:
    url = f"{GRAPH_BASE}/groups/{quote(group_id)}/{relation}/microsoft.graph.user?$select=id&$top=999"
    return {str(row["id"]).lower() for row in await http.get_all(url) if row.get("id")}


class _Resolver:
    def __init__(self, http: AccessHttp, members: Any, tenant_id: str, provider_type: str) -> None:
        self._http = http
        self._members = members
        self._tenant_id = tenant_id
        self._provider_type = provider_type

    def _linked(self, object_ids: set[str]) -> set[str]:
        linked: set[str] = self._members.linked_user_ids(self._tenant_id, object_ids, provider_type=self._provider_type)
        return linked

    def _holding(self, principals: list[Principal]) -> set[str]:
        holding: set[str] = self._members.users_holding(self._tenant_id, principals)
        return holding

    async def affected_users(self, plan: DirectoryPagePlan) -> set[str]:
        object_ids = set(plan.users)
        gone = set(plan.removed_groups)
        for group_id in sorted(plan.expand):
            try:
                object_ids |= await _group_user_ids(self._http, group_id, "transitiveMembers")
            except SharePointGraphError as exc:
                if exc.status_code not in GROUP_GONE_STATUS:
                    raise
                gone.add(group_id)
        users = self._linked(object_ids)
        for group_id in sorted(plan.changed_groups):
            try:
                users |= await self._regained(group_id)
            except SharePointGraphError as exc:
                if exc.status_code not in GROUP_GONE_STATUS:
                    raise
                gone.add(group_id)
        return users | self._holding(_group_principals(gone))

    async def _regained(self, group_id: str) -> set[str]:
        members = self._linked(await _group_user_ids(self._http, group_id, "transitiveMembers"))
        owners = self._linked(await _group_user_ids(self._http, group_id, "owners"))
        held_member = self._holding([Principal(PrincipalKind.ENTRA_GROUP.value, group_id)])
        held_owner = self._holding([Principal(PrincipalKind.M365_GROUP_OWNERS.value, group_id)])
        return (members - held_member) | (owners - held_owner)


def consent_denied(row: dict[str, Any], now: datetime) -> bool:
    until = row.get("consent_denied_until")
    return until is not None and until > now


async def run_directory_delta(connection_id: str) -> dict[str, Any]:
    from app.worker.kinds_sharepoint_access import enqueue_users_refresh
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import sharepoint_directory_sync_repo, sharepoint_memberships_repo

    repo = sharepoint_directory_sync_repo()
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    tenant_id = settings.tenant_id.lower()
    stats: dict[str, Any] = {"pages": 0, "rows": 0, "marked": 0, "restarted": [], "consent_denied": []}
    failures: list[SharePointGraphError] = []
    async with access_http(settings) as http:
        deadline = time.monotonic() + DIRECTORY_BUDGET_S
        resolver = _Resolver(http, sharepoint_memberships_repo(), tenant_id, entra_provider_type())
        reader = _Reader(http, repo, resolver, connection_id, tenant_id, deadline, stats)
        try:
            for resource in DIRECTORY_RESOURCES:
                failure = await reader.read_round(resource)
                if failure is not None:
                    failures.append(failure)
        except DeltaBudgetSpent:
            stats["continue"] = True
        finally:
            due_at = stats.get("due_at")
            if due_at is not None:
                try:
                    enqueue_users_refresh(connection_id, run_after=due_at)
                except Exception:
                    logger.exception(
                        "sharepoint users refresh after a directory delta was not queued; the next tick queues it"
                    )
                stats["due_at"] = due_at.isoformat()
        await _ensure_subscriptions(http, connection_id, stats)
    if failures:
        raise failures[0]
    return stats


async def _ensure_subscriptions(http: AccessHttp, connection_id: str, stats: dict[str, Any]) -> None:
    from connectors.sharepoint.directory_subscriptions import ensure_directory_subscriptions
    from src.sharepoint_access.membership_refresh import document_access_on

    if not document_access_on():
        return
    try:
        stats["subscriptions"] = await ensure_directory_subscriptions(http, connection_id, datetime.now(UTC))
    except Exception:
        logger.exception("sharepoint directory subscriptions of connection %s were not ensured", connection_id)


class _Reader:
    def __init__(
        self,
        http: AccessHttp,
        repo: Any,
        resolver: _Resolver,
        connection_id: str,
        tenant_id: str,
        deadline: float,
        stats: dict[str, Any],
    ) -> None:
        self._http = http
        self._repo = repo
        self._resolver = resolver
        self._connection_id = connection_id
        self._tenant_id = tenant_id
        self._deadline = deadline
        self._stats = stats

    async def read_round(self, resource: str) -> SharePointGraphError | None:
        while True:
            now = datetime.now(UTC)
            row = self._repo.rows(self._connection_id).get(resource)
            if row is None or consent_denied(row, now):
                return None
            target = next_round(int(row["requested_gen"]), int(row["completed_gen"]))
            if target is None:
                return None
            try:
                await self._read(resource, row)
            except SharePointGraphError as exc:
                if exc.status_code == 403:
                    self._repo.record_failure(
                        self._connection_id, resource, str(exc), consent_denied_until=now + CONSENT_BACKOFF
                    )
                    self._stats["consent_denied"].append(resource)
                    return None
                self._repo.record_failure(self._connection_id, resource, str(exc))
                logger.warning(
                    "sharepoint directory delta of %s failed for connection %s: %s", resource, self._connection_id, exc
                )
                return exc
            self._repo.commit_round(self._connection_id, resource, target)

    async def _read(self, resource: str, row: dict[str, Any]) -> None:
        if row.get("next_link"):
            try:
                await self._read_chain(resource, str(row["next_link"]))
                return
            except SharePointGraphError as exc:
                if exc.status_code not in (400, 410):
                    raise
                self._repo.drop_next_link(self._connection_id, resource)
        if row.get("delta_link"):
            try:
                await self._read_chain(resource, str(row["delta_link"]))
                return
            except SharePointGraphError as exc:
                if exc.status_code != 410:
                    raise
        params = {"$select": DELTA_SELECT[resource], "$deltatoken": "latest"}
        cursor = check_feed_link(
            await latest_cursor(self._http, DELTA_URLS[resource], params), urlsplit(DELTA_URLS[resource]).path
        )
        if cursor is None:
            raise SharePointGraphError(f"{resource} delta answered without a delta link", status_code=None)
        due_at = datetime.now(UTC) + REPLICATION_DELAY
        self._stats["marked"] += self._repo.restart_from(
            self._connection_id, resource, cursor, tenant_id=self._tenant_id, due_at=due_at
        )
        self._stats["restarted"].append(resource)
        self._note_due(due_at)

    async def _read_chain(self, resource: str, url: str) -> None:
        feed_path = urlsplit(DELTA_URLS[resource]).path
        async for page in iter_delta_pages(self._http, url, deadline=self._deadline, feed_path=feed_path):
            self._stats["pages"] += 1
            self._stats["rows"] += len(page.rows)
            users = await self._resolver.affected_users(plan_directory_page(resource, page.rows))
            due_at = datetime.now(UTC) + REPLICATION_DELAY
            self._stats["marked"] += self._repo.commit_page(
                self._connection_id,
                resource,
                next_link=page.next_link,
                delta_link=page.delta_link,
                tenant_id=self._tenant_id,
                user_ids=users,
                due_at=due_at,
            )
            if users:
                self._note_due(due_at)

    def _note_due(self, due_at: datetime) -> None:
        current = self._stats.get("due_at")
        self._stats["due_at"] = due_at if current is None else max(current, due_at)
