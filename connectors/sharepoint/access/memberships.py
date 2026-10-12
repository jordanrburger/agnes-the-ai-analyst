from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.principals import map_site_group_members
from connectors.sharepoint.access.walk import access_http, load_connection
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from connectors.sharepoint.sp_rest import Forbidden, SpRest, levels_without_open_items
from src.models.sharepoint_access import PrincipalKind
from src.sharepoint_access.settings import access_settings
from src.sharepoint_access.store_types import Principal

logger = logging.getLogger(__name__)

MEMBER_USER_TYPE = "Member"


def _entra_provider_type() -> str:
    from app.auth import sso_presets

    return sso_presets.provider_type_of(sso_presets.ENTRA)


async def _group_ids(http: AccessHttp, url: str) -> list[str]:
    return sorted({str(row["id"]).lower() for row in await http.get_all(url) if row.get("id")})


async def refresh_user(http: AccessHttp, repo: Any, user: dict[str, Any], tenant_id: str) -> str:
    user_id, oid = str(user["user_id"]), str(user["object_id"]).lower()
    base = f"{GRAPH_BASE}/users/{quote(oid)}"
    try:
        profile = await http.get_json(base, params={"$select": "id,accountEnabled,userType"})
        groups = await _group_ids(http, f"{base}/transitiveMemberOf/microsoft.graph.group?$select=id&$top=999")
        owned = await _group_ids(http, f"{base}/ownedObjects/microsoft.graph.group?$select=id&$top=999")
    except SharePointGraphError as exc:
        repo.record_user_attempt_failed(user_id, tenant_id=tenant_id, object_id=oid, error=str(exc))
        return "failed"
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


async def refresh_site(
    http: AccessHttp, repo: Any, connection_id: str, site_id: str, site_url: str, tenant_id: str
) -> dict[str, int]:
    counts = {"groups": 0, "forbidden": 0, "failed": 0}
    rest = SpRest(http, site_url)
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
    for group in await rest.site_groups():
        group_id, title = str(group.get("Id")), group.get("Title")
        counts["groups"] += 1
        try:
            users = await rest.group_members(group_id)
        except SharePointGraphError as exc:
            counts["failed"] += 1
            repo.record_site_group_attempt_failed(connection_id, site_id, group_id, title=title, error=str(exc))
            continue
        if isinstance(users, Forbidden):
            counts["forbidden"] += 1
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
            continue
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
    return counts


async def refresh_connection(connection_id: str) -> dict[str, Any]:
    from src.repositories import sharepoint_acl_repo, sharepoint_memberships_repo

    connection = load_connection(connection_id)
    settings = resolve_sharepoint_settings(connection)
    tenant_id = settings.tenant_id.lower()
    repo = sharepoint_memberships_repo()
    sites = {d["site_id"]: d["web_url"] for d in sharepoint_acl_repo().drive_status(connection_id) if d.get("site_id")}
    summary: dict[str, Any] = {"sites": 0, "users_ok": 0, "users_failed": 0, "groups": 0, "forbidden_groups": 0}
    async with access_http(settings) as http:
        for site_id, site_url in sites.items():
            try:
                counts = await refresh_site(http, repo, connection_id, site_id, site_url, tenant_id)
            except SharePointGraphError as exc:
                logger.warning("sharepoint site refresh failed: connection=%s site=%s: %s", connection_id, site_id, exc)
                continue
            summary["sites"] += 1
            summary["groups"] += counts["groups"]
            summary["forbidden_groups"] += counts["forbidden"]
        older = datetime.now(UTC) - timedelta(hours=access_settings().refresh_interval_hours)
        for user in repo.users_due(tenant_id, older, provider_type=_entra_provider_type()):
            outcome = await refresh_user(http, repo, user, tenant_id)
            summary["users_ok" if outcome == "ok" else "users_failed"] += 1
    return summary
