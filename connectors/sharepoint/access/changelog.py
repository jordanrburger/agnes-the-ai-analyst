from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_batch import batch_get
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.sp_rest import SpRest

FLAGS = (
    "RoleAssignmentAdd",
    "RoleAssignmentDelete",
    "SecurityPolicy",
    "Rename",
    "Item",
    "List",
    "Web",
    "File",
    "Folder",
)
FETCH_LIMIT = 1000
MAX_ITEMS = 120
ASSIGNMENT_TYPES = frozenset({11, 12, 17, 18})
RENAME = 4
KNOWN_KINDS = frozenset({"SP.ChangeItem", "SP.ChangeList", "SP.ChangeWeb"})
MAPPING_UNITS = 1


def start_token(cursor: str | None, site_guid: str) -> str | None:
    if not cursor:
        return None
    values = parse_qs(urlsplit(cursor).query).get("token") or []
    if not values:
        return None
    raw = values[0]
    try:
        decoded = unquote(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode())
    except (ValueError, UnicodeDecodeError):
        return None
    tick = next((part for part in decoded.split(";") if part.isdigit() and len(part) == 18), None)
    return f"1;1;{site_guid};{tick};-1" if tick else None


@dataclass
class ChangeScan:
    status: str = "ok"
    reason: str | None = None
    assigned: set[int] = field(default_factory=set)
    renamed: set[int] = field(default_factory=set)
    rows: int = 0
    pages: int = 0
    known_refresh: str | None = None
    next_token: str | None = None


def classify(rows: list[dict[str, Any]], list_id: str, web_id: str, scan: ChangeScan) -> None:
    for row in rows:
        kind = str((row.get("__metadata") or {}).get("type") or "")
        change = row.get("ChangeType")
        if kind == "SP.ChangeItem" and str(row.get("ListId") or "").lower() == list_id.lower():
            item = row.get("ItemId")
            if not isinstance(item, int):
                if change in ASSIGNMENT_TYPES or change == RENAME:
                    scan.status, scan.reason = "fallback", "item_without_id"
                continue
            if change in ASSIGNMENT_TYPES:
                scan.assigned.add(item)
            elif change == RENAME:
                scan.renamed.add(item)
        elif kind == "SP.ChangeList" and str(row.get("ListId") or "").lower() == list_id.lower():
            if change in ASSIGNMENT_TYPES:
                scan.known_refresh = scan.known_refresh or "list_level"
        elif kind == "SP.ChangeWeb" and str(row.get("WebId") or "").lower() == web_id.lower():
            if change in ASSIGNMENT_TYPES:
                scan.known_refresh = scan.known_refresh or "web_level"
        elif kind not in KNOWN_KINDS and change in ASSIGNMENT_TYPES:
            scan.status, scan.reason = "fallback", "unrecognized_row"


async def read_changes(
    http: AccessHttp, web_url: str, token: str, list_id: str, web_id: str, deadline: float
) -> ChangeScan:
    scan = ChangeScan(next_token=token)
    rest = SpRest(http, web_url)
    while True:
        try:
            rows = await rest.changes(scan.next_token or token, FLAGS, FETCH_LIMIT)
        except SharePointGraphError as exc:
            scan.status, scan.reason = "fallback", f"http_{exc.status_code}"
            return scan
        scan.pages += 1
        scan.rows += len(rows)
        classify(rows, list_id, web_id, scan)
        if rows:
            scan.next_token = str(((rows[-1].get("ChangeToken") or {}).get("StringValue")) or scan.next_token)
        if scan.status != "ok":
            return scan
        if len(scan.assigned) + len(scan.renamed) > MAX_ITEMS:
            scan.status, scan.reason = "fallback", "too_many_items"
            return scan
        if len(rows) < FETCH_LIMIT:
            return scan
        if time.monotonic() > deadline:
            scan.status = "continue"
            return scan


class MappingFailed(Exception):
    pass


async def drive_items(http: AccessHttp, drive_id: str, list_items: set[int]) -> dict[int, dict[str, Any]]:
    drive = quote(drive_id, safe="!")
    paths = {
        item: f"/drives/{drive}/list/items/{item}/driveItem?$select=id,parentReference,folder,file"
        for item in sorted(list_items)
    }
    results = await batch_get(http, list(paths.values()), units_per_request=MAPPING_UNITS)
    found: dict[int, dict[str, Any]] = {}
    for item, path in paths.items():
        sub = results.get(path)
        if sub is not None and sub.status == 404:
            continue
        if sub is None or sub.status != 200 or not isinstance(sub.body, dict) or not sub.body.get("id"):
            raise MappingFailed(f"list item {item} answered {sub.status if sub is not None else 'nothing'}")
        found[item] = sub.body
    return found


async def drive_list(http: AccessHttp, drive_id: str) -> str:
    body = await http.get_json(f"{GRAPH_BASE}/drives/{quote(drive_id, safe='!')}/list", params={"$select": "id"})
    return str(body["id"])
