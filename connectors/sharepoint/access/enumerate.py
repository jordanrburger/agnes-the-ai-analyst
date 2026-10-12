from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass, field
from urllib.parse import quote

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_client import GRAPH_BASE

ACL_PREFER = "hierarchicalsharing, deltashowsharingchanges, deltashowremovedasdeleted, deltatraversepermissiongaps"
DELTA_SELECT = "id,parentReference,shared,folder,file,deleted,root"
PAGE_SIZE = 999


class EnumerationInvalid(RuntimeError):
    pass


@dataclass
class DriveInventory:
    drive_id: str
    root_id: str | None = None
    parents: dict[str, str | None] = field(default_factory=dict)
    shared: set[str] = field(default_factory=set)
    files_seen: set[str] = field(default_factory=set)
    pages: int = 0
    rows: int = 0
    distinct_items: int = 0
    seconds: float = 0.0


def delta_url(drive_id: str) -> str:
    return f"{GRAPH_BASE}/drives/{quote(drive_id, safe='!')}/root/delta"


async def latest_cursor(http: AccessHttp, drive_id: str, *, acl: bool) -> str | None:
    headers = {"Prefer": ACL_PREFER} if acl else None
    params = {"token": "latest"}
    if acl:
        params["$select"] = DELTA_SELECT
    page = await http.get_json(delta_url(drive_id), headers=headers, params=params)
    link = page.get("@odata.deltaLink")
    return str(link) if link else None


async def enumerate_drive(http: AccessHttp, drive_id: str, ingested_item_ids: Collection[str]) -> DriveInventory:
    started = time.monotonic()
    inv = DriveInventory(drive_id=drive_id)
    seen: set[str] = set()
    root_shared = False
    url: str | None = f"{delta_url(drive_id)}?$select={DELTA_SELECT}&$top={PAGE_SIZE}"
    headers = {"Prefer": ACL_PREFER}
    while url:
        page = await http.get_json(url, headers=headers)
        inv.pages += 1
        for row in page.get("value") or []:
            inv.rows += 1
            item_id = row.get("id")
            if not item_id or "deleted" in row:
                continue
            seen.add(item_id)
            parent = (row.get("parentReference") or {}).get("id")
            if "root" in row:
                inv.root_id = item_id
                inv.parents[item_id] = None
                root_shared = root_shared or "shared" in row
            elif "folder" in row:
                inv.parents[item_id] = parent
            elif item_id in ingested_item_ids:
                inv.parents[item_id] = parent
                inv.files_seen.add(item_id)
            if "shared" in row:
                inv.shared.add(item_id)
        url = page.get("@odata.nextLink")
    inv.distinct_items = len(seen)
    inv.seconds = round(time.monotonic() - started, 1)
    if inv.root_id is None or not root_shared:
        raise EnumerationInvalid(
            f"drive {drive_id}: the enumeration's root row carries no 'shared' facet, so the sharing Prefer "
            "or $select was not applied"
        )
    return inv
