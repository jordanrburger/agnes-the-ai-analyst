from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.principals import map_site_group_members
from connectors.sharepoint.access.walk import ACCESS_SHARE, FULL_SHARE, access_http, load_connection
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from connectors.sharepoint.sp_rest import Forbidden, SpRest, levels_without_open_items
from src.models.sharepoint_access import PrincipalKind
from src.sharepoint_access import read_model
from src.sharepoint_access.settings import FAILED_RETRY_BACKOFF, REQUESTED_RETRY_BACKOFF, access_settings
from src.sharepoint_access.store_types import Principal

logger = logging.getLogger(__name__)

MEMBER_USER_TYPE = "Member"


def entra_provider_type() -> str:
    from app.auth import sso_presets

    return sso_presets.provider_type_of(sso_presets.ENTRA)


async def _group_ids(http: AccessHttp, url: str) -> list[str]:
    return sorted({str(row["id"]).lower() for row in await http.get_all(url) if row.get("id")})


async def _profile(http: AccessHttp, base: str) -> dict[str, Any] | None:
    try:
        profile: dict[str, Any] = await http.get_json(base, params={"$select": "id,accountEnabled,userType"})
    except SharePointGraphError as exc:
        if exc.status_code == 404:
            return None
        raise
    return profile


async def refresh_user(http: AccessHttp, repo: Any, user: dict[str, Any], tenant_id: str) -> str:
    user_id, oid = str(user["user_id"]), str(user["object_id"]).lower()
    base = f"{GRAPH_BASE}/users/{quote(oid)}"
    try:
        profile = await _profile(http, base)
        if profile is None:
            groups, owned = [], []
        else:
            groups = await _group_ids(http, f"{base}/transitiveMemberOf/microsoft.graph.group?$select=id&$top=999")
            owned = await _group_ids(http, f"{base}/ownedObjects/microsoft.graph.group?$select=id&$top=999")
    except SharePointGraphError as exc:
        repo.record_user_attempt_failed(user_id, tenant_id=tenant_id, object_id=oid, error=str(exc))
        return "failed"
    profile = profile or {"accountEnabled": False}
    enabled = bool(profile.get("accountEnabled"))
    user_type = profile.get("userType")
    members: set[Principal] = set()
    if enabled:
        members.add(Principal(PrincipalKind.ENTRA_USER.value, oid))
        members.update(Principal(PrincipalKind.ENTRA_GROUP.value, g) for g in groups)
        members.update(Principal(PrincipalKind.M365_GROUP_OWNERS.value, g) for g in owned)
        if user_type == MEMBER_USER_TYPE:
            members.add(Principal(PrincipalKind.TENANT_MEMBERS.value, tenant_id.lower()))
            members.add(Principal(PrincipalKind.TENANT_ALL.value, tenant_id.lower()))
    repo.replace_user_snapshot(
        user_id,
        tenant_id=tenant_id,
        object_id=oid,
        account_enabled=enabled,
        user_type=str(user_type) if user_type else None,
        members=members,
    )
    return "ok"


PART_DEADLINE_S = 45.0


def _retry_before() -> datetime:
    return datetime.now(UTC) - FAILED_RETRY_BACKOFF


def requested_retry_before() -> datetime | None:
    return datetime.now(UTC) - REQUESTED_RETRY_BACKOFF if read_model.current() == "document" else None


def _group_sort_key(group: dict[str, Any]) -> int:
    try:
        return int(group.get("Id"))
    except (TypeError, ValueError):
        return -1


async def _refresh_site_policy(rest: SpRest, repo: Any, connection_id: str, site_id: str, site_url: str) -> None:
    try:
        definitions = await rest.role_definitions()
        role_status, levels = "ok", levels_without_open_items(definitions)
    except SharePointGraphError:
        role_status, levels = "failed", None
    repo.upsert_site_policy(
        connection_id,
        site_id,
        web_url=site_url,
        status="unknown",
        role_definitions_status=role_status,
        levels_without_open_items=levels,
    )


async def _refresh_group(
    rest: SpRest, repo: Any, connection_id: str, site_id: str, group: dict[str, Any], tenant_id: str
) -> str:
    group_id, title = str(group.get("Id")), group.get("Title")
    try:
        users = await rest.group_members(group_id)
    except SharePointGraphError as exc:
        repo.record_site_group_attempt_failed(connection_id, site_id, group_id, title=title, error=str(exc))
        return "failed"
    if isinstance(users, Forbidden):
        previous = repo.replace_site_group_snapshot(
            connection_id, site_id, group_id, title=title, status="forbidden", members=()
        )
        if previous != "forbidden":
            logger.info(
                "sharepoint site group membership is hidden and grants nobody: connection=%s site=%s "
                "group=%s reason=members answer 403",
                connection_id,
                site_id,
                group_id,
            )
        return "forbidden"
    principals, skipped = map_site_group_members(list(users), tenant_id)
    if skipped:
        logger.info(
            "sharepoint site group members not mapped: connection=%s site=%s group=%s count=%d claim_types=%s",
            connection_id,
            site_id,
            group_id,
            len(skipped),
            ",".join(sorted({login.split("|")[0] or "none" for login in skipped})),
        )
    repo.replace_site_group_snapshot(connection_id, site_id, group_id, title=title, status="ok", members=principals)
    return "ok"


async def refresh_site_groups(
    http: AccessHttp,
    repo: Any,
    connection_id: str,
    site_id: str,
    site_url: str,
    tenant_id: str,
    *,
    after_group: int | None,
    deadline: float,
) -> tuple[dict[str, int], int | None]:
    counts = {"groups": 0, "forbidden": 0, "failed": 0}
    rest = SpRest(http, site_url)
    if after_group is None:
        await _refresh_site_policy(rest, repo, connection_id, site_id, site_url)
    groups = sorted(await rest.site_groups(), key=_group_sort_key)
    pending = [g for g in groups if after_group is None or _group_sort_key(g) > after_group]
    last: int | None = None
    for group in pending:
        if last is not None and time.monotonic() >= deadline:
            return counts, last
        outcome = await _refresh_group(rest, repo, connection_id, site_id, group, tenant_id)
        counts["groups"] += 1
        last = _group_sort_key(group)
        if outcome != "ok":
            counts[outcome] += 1
    return counts, None


async def refresh_due_users(
    http: AccessHttp, repo: Any, tenant_id: str, *, pass_started_at: datetime, deadline: float
) -> tuple[dict[str, int], bool]:
    counts = {"users_ok": 0, "users_failed": 0}
    older = datetime.now(UTC) - timedelta(hours=access_settings().membership_refresh_interval_hours)
    provider_type = entra_provider_type()
    while True:
        if counts["users_ok"] + counts["users_failed"] and time.monotonic() >= deadline:
            return counts, True
        user = repo.next_due_user(
            tenant_id,
            older,
            provider_type=provider_type,
            retry_failed_before=_retry_before(),
            pass_started_at=pass_started_at,
            retry_requested_before=requested_retry_before(),
        )
        if user is None:
            return counts, False
        outcome = await _attempt_user(http, repo, user, tenant_id)
        counts["users_ok" if outcome == "ok" else "users_failed"] += 1


async def _attempt_user(http: AccessHttp, repo: Any, user: dict[str, Any], tenant_id: str) -> str:
    user_id, oid = str(user["user_id"]), str(user["object_id"]).lower()
    repo.start_user_attempt(user_id, tenant_id=tenant_id, object_id=oid)
    try:
        return await refresh_user(http, repo, user, tenant_id)
    except Exception as exc:
        repo.record_user_attempt_failed(
            user_id, tenant_id=tenant_id, object_id=oid, error=f"{type(exc).__name__}: {exc}"
        )
        raise


def connection_sites(connection_id: str) -> dict[str, str]:
    from src.repositories import sharepoint_acl_repo

    return {d["site_id"]: d["web_url"] for d in sharepoint_acl_repo().drive_status(connection_id) if d.get("site_id")}


async def refresh_part(connection_id: str, part: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from src.repositories import sharepoint_memberships_repo

    connection = load_connection(connection_id)
    settings = resolve_sharepoint_settings(connection)
    tenant_id = settings.tenant_id.lower()
    repo = sharepoint_memberships_repo()
    deadline = time.monotonic() + PART_DEADLINE_S
    try:
        return await _refresh_part(connection_id, part, settings, tenant_id, repo, deadline)
    except Exception as exc:
        if part["kind"] == "site":
            repo.record_site_attempt_failed(connection_id, str(part["site_id"]), f"{type(exc).__name__}: {exc}")
        raise


async def _refresh_part(
    connection_id: str, part: dict[str, Any], settings: Any, tenant_id: str, repo: Any, deadline: float
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    async with access_http(settings, share=FULL_SHARE if part["kind"] == "users" else ACCESS_SHARE) as http:
        if part["kind"] == "site":
            site_id = str(part["site_id"])
            site_url = connection_sites(connection_id).get(site_id)
            if site_url is None:
                return {"site_id": site_id, "status": "site_gone"}, None
            counts, next_group = await refresh_site_groups(
                http,
                repo,
                connection_id,
                site_id,
                site_url,
                tenant_id,
                after_group=part.get("after_group"),
                deadline=deadline,
            )
            follow = None if next_group is None else {"kind": "site", "site_id": site_id, "after_group": next_group}
            return {"site_id": site_id, **counts}, follow
        started = part.get("pass_started_at")
        pass_started_at = datetime.fromisoformat(started) if started else datetime.now(UTC)
        counts_u, more = await refresh_due_users(
            http, repo, tenant_id, pass_started_at=pass_started_at, deadline=deadline
        )
        follow = (
            {"kind": "users", "pass_started_at": pass_started_at.isoformat(), "slice": int(part.get("slice") or 0) + 1}
            if more
            else None
        )
        return counts_u, follow
