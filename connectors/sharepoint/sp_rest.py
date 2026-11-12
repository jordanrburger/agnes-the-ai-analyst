from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from connectors.sharepoint.access.http import AccessHttp, HostNotAllowed
from connectors.sharepoint.graph_client import SharePointGraphError

VIEW_LIST_ITEMS = 0x1
OPEN_ITEMS = 0x20
_HEADERS = {"Accept": "application/json;odata=nometadata"}


class Forbidden:
    pass


FORBIDDEN = Forbidden()


def _low_permissions(base_permissions: Any) -> int:
    low = base_permissions.get("Low", 0) if isinstance(base_permissions, dict) else 0
    try:
        return int(low)
    except (TypeError, ValueError):
        return 0


def levels_without_open_items(role_definitions: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for definition in role_definitions:
        if definition.get("RoleTypeKind") != 0 or definition.get("Hidden"):
            continue
        low = _low_permissions(definition.get("BasePermissions"))
        if low & VIEW_LIST_ITEMS and not low & OPEN_ITEMS:
            names.append(str(definition.get("Name")))
    return names


class SpRest:
    def __init__(self, http: AccessHttp, site_web_url: str) -> None:
        self._http = http
        self._web = site_web_url.rstrip("/")
        http.allow_sharepoint_host(site_web_url)

    async def _get_all(self, url: str) -> list[dict[str, Any]] | Forbidden:
        values: list[dict[str, Any]] = []
        next_url: str | None = url
        while next_url:
            resp = await self._http.request("GET", next_url, headers=_HEADERS)
            if resp.status_code == 403:
                return FORBIDDEN
            if resp.status_code != 200:
                raise SharePointGraphError(
                    f"SharePoint REST GET failed: HTTP {resp.status_code}", status_code=resp.status_code
                )
            page = resp.json()
            values.extend(page.get("value") or [])
            next_url = page.get("odata.nextLink") or page.get("@odata.nextLink")
            if next_url and not self._within_site_api(next_url):
                raise HostNotAllowed(f"SharePoint REST next link leaves the site API: {urlsplit(next_url).path}")
        return values

    def _within_site_api(self, url: str) -> bool:
        target, site = urlsplit(url), urlsplit(self._web)
        return (
            target.scheme == "https"
            and not target.username
            and not target.password
            and (target.hostname or "").lower() == (site.hostname or "").lower()
            and target.port in (None, 443)
            and target.path.lower().startswith(f"{site.path.rstrip('/')}/_api/".lower())
        )

    async def _list(self, url: str) -> list[dict[str, Any]]:
        result = await self._get_all(url)
        if isinstance(result, Forbidden):
            raise SharePointGraphError("SharePoint REST GET failed: HTTP 403", status_code=403)
        return result

    async def site_groups(self) -> list[dict[str, Any]]:
        return await self._list(f"{self._web}/_api/web/sitegroups?$select=Id,Title,OnlyAllowMembersViewMembership")

    async def group_members(self, group_id: int | str) -> list[dict[str, Any]] | Forbidden:
        return await self._get_all(
            f"{self._web}/_api/web/sitegroups({group_id})/users?$select=Id,LoginName,PrincipalType,AadObjectId"
        )

    async def role_definitions(self) -> list[dict[str, Any]]:
        return await self._list(
            f"{self._web}/_api/web/roledefinitions?$select=Name,BasePermissions,RoleTypeKind,Hidden"
        )

    async def changes(self, start_token: str, flags: tuple[str, ...], fetch_limit: int) -> list[dict[str, Any]]:
        query = {
            "__metadata": {"type": "SP.ChangeQuery"},
            **{flag: True for flag in flags},
            "ChangeTokenStart": {"__metadata": {"type": "SP.ChangeToken"}, "StringValue": start_token},
            "FetchLimit": str(fetch_limit),
        }
        resp = await self._http.request(
            "POST",
            f"{self._web}/_api/site/getchanges",
            headers={"Accept": "application/json;odata=verbose", "Content-Type": "application/json;odata=verbose"},
            json={"query": query},
        )
        if resp.status_code != 200:
            raise SharePointGraphError(
                f"SharePoint REST getchanges failed: HTTP {resp.status_code}", status_code=resp.status_code
            )
        return list(((resp.json().get("d") or {}).get("results")) or [])
