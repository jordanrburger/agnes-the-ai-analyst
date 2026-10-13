from __future__ import annotations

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


def first_page_url(drive_id: str) -> str:
    return f"{delta_url(drive_id)}?$select={DELTA_SELECT}&$top={PAGE_SIZE}"


@dataclass
class PageRows:
    staged: list[tuple[str, str | None, str, bool]] = field(default_factory=list)
    rows: int = 0
    root_id: str | None = None
    root_shared: bool = False


def stage_page(page: dict, ingested_item_ids: Collection[str]) -> PageRows:
    out = PageRows()
    for row in page.get("value") or []:
        out.rows += 1
        item_id = row.get("id")
        if not item_id or "deleted" in row:
            continue
        parent = (row.get("parentReference") or {}).get("id")
        shared = "shared" in row
        if "root" in row:
            out.root_id = item_id
            out.root_shared = out.root_shared or shared
            out.staged.append((item_id, None, "root", shared))
        elif "folder" in row:
            out.staged.append((item_id, parent, "folder", shared))
        elif item_id in ingested_item_ids:
            out.staged.append((item_id, parent, "file", shared))
        elif shared:
            out.staged.append((item_id, None, "other", True))
    return out


def inventory_from_staged(drive_id: str, staged: list[tuple[str, str | None, str, bool]]) -> DriveInventory:
    inv = DriveInventory(drive_id=drive_id)
    for item_id, parent_id, kind, shared in staged:
        if kind == "root":
            inv.root_id = item_id
            inv.parents[item_id] = None
        elif kind in ("folder", "file"):
            inv.parents[item_id] = parent_id
        if kind == "file":
            inv.files_seen.add(item_id)
        if shared:
            inv.shared.add(item_id)
    return inv
