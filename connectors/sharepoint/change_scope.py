from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from connectors.sharepoint import graph_client
from connectors.sharepoint.drive_paths import scope_kind
from connectors.sharepoint.graph_client import SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from connectors.sharepoint.subscriptions import subscription_state

logger = logging.getLogger(__name__)

IN_SCOPE = "in_scope"
OUT_OF_SCOPE = "out_of_scope"
UNKNOWN = "unknown"

CURSORS_KEY = "webhook_delta_cursors"
MAX_DELTA_PAGES = 5

_RESOURCE_DRIVE_RE = re.compile(r"^/?drives/([A-Za-z0-9!_.,:=-]+)/root$")


@dataclass(frozen=True)
class DriveAssessment:
    drive_id: str | None
    verdict: str
    reason: str
    cursor: str | None = None


async def _graph_token(connection: dict[str, Any]) -> str:
    settings = resolve_sharepoint_settings(connection)
    return await graph_client.get_app_token(
        settings.tenant_id, settings.client_id, settings.private_key, client_secret=settings.client_secret
    )


def stored_cursors(connection: dict[str, Any]) -> dict[str, str]:
    extraction = (connection.get("config") or {}).get("extraction")
    raw = extraction.get(CURSORS_KEY) if isinstance(extraction, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {drive_id: link for drive_id, link in raw.items() if isinstance(drive_id, str) and isinstance(link, str)}


def notification_drive_id(connection: dict[str, Any], notification: dict[str, Any]) -> str | None:
    subscription_id = notification.get("subscriptionId")
    if isinstance(subscription_id, str):
        for record in subscription_state(connection):
            if record["subscription_id"] == subscription_id:
                return record["drive_id"]
    resource = notification.get("resource")
    if isinstance(resource, str):
        match = _RESOURCE_DRIVE_RE.match(resource)
        if match:
            return match.group(1)
    return None


def items_touch_folders(items: Iterable[dict[str, Any]], folder_ids: set[str]) -> str:
    seen_any = False
    unattributable = False
    for item in items:
        if not isinstance(item, dict):
            continue
        seen_any = True
        parent = item.get("parentReference")
        parent_id = parent.get("id") if isinstance(parent, dict) else None
        if item.get("id") in folder_ids or parent_id in folder_ids:
            return IN_SCOPE
        if item.get("deleted") is not None:
            unattributable = True
    if not seen_any or unattributable:
        return UNKNOWN
    return OUT_OF_SCOPE


def _drive_scope_split(connection: dict[str, Any], drive_id: str) -> tuple[bool, bool, set[str]]:
    scopes = (connection.get("config") or {}).get("scopes")
    whole_drive = False
    unresolvable = False
    folder_ids: set[str] = set()
    for scope in scopes if isinstance(scopes, list) else []:
        if not isinstance(scope, dict):
            continue
        scope_id = str(scope.get("source_scope_id") or "")
        kind = scope_kind(scope_id)
        if kind == "drive":
            whole_drive = whole_drive or scope_id == drive_id
        elif kind == "site":
            unresolvable = True
        elif scope.get("drive_id") == drive_id:
            folder_ids.add(scope_id)
        elif not scope.get("drive_id"):
            unresolvable = True
    return whole_drive, unresolvable, folder_ids


async def _reseed(token: str, drive_id: str) -> str | None:
    try:
        body = await graph_client.get_drive_delta_page(token, drive_id, None)
    except Exception:
        logger.warning("sharepoint change scope: could not re-seed the delta cursor for a drive", exc_info=True)
        return None
    link = body.get("@odata.deltaLink")
    return link if isinstance(link, str) and link else None


async def _read_delta(token: str, drive_id: str, cursor: str) -> tuple[list[dict[str, Any]], str | None, bool]:
    items: list[dict[str, Any]] = []
    link: str | None = cursor
    for _ in range(MAX_DELTA_PAGES + 1):
        body = await graph_client.get_drive_delta_page(token, drive_id, link)
        items.extend(item for item in body.get("value") or [] if isinstance(item, dict))
        next_link = body.get("@odata.nextLink")
        if not next_link:
            delta_link = body.get("@odata.deltaLink")
            return items, delta_link if isinstance(delta_link, str) and delta_link else None, False
        link = next_link if isinstance(next_link, str) else None
        if link is None:
            return items, None, False
    return items, None, True


async def assess_drive(connection: dict[str, Any], drive_id: str) -> DriveAssessment:
    whole_drive, unresolvable, folder_ids = _drive_scope_split(connection, drive_id)
    if whole_drive:
        return DriveAssessment(drive_id, IN_SCOPE, "whole_drive_scope")
    if unresolvable:
        return DriveAssessment(drive_id, UNKNOWN, "scope_cannot_be_attributed")
    if not folder_ids:
        return DriveAssessment(drive_id, OUT_OF_SCOPE, "no_scope_on_drive")

    try:
        token = await _graph_token(connection)
        cursor = stored_cursors(connection).get(drive_id)
        if cursor is None or graph_client.graph_path_from_link(cursor) is None:
            return DriveAssessment(drive_id, UNKNOWN, "no_cursor", await _reseed(token, drive_id))
        try:
            items, new_cursor, overflowed = await _read_delta(token, drive_id, cursor)
        except SharePointGraphError as exc:
            if exc.status_code == 410:
                return DriveAssessment(drive_id, UNKNOWN, "cursor_expired", await _reseed(token, drive_id))
            raise
    except Exception as exc:
        logger.warning("sharepoint change scope: delta read failed (%s); treating the change as in doubt", exc)
        return DriveAssessment(drive_id, UNKNOWN, "delta_read_failed")

    if overflowed:
        return DriveAssessment(drive_id, UNKNOWN, "delta_too_large", await _reseed(token, drive_id))
    verdict = items_touch_folders(items, folder_ids)
    reason = {IN_SCOPE: "scope_folder_changed", OUT_OF_SCOPE: "outside_scopes", UNKNOWN: "unattributable_change"}[
        verdict
    ]
    return DriveAssessment(drive_id, verdict, reason, new_cursor)


def combine(assessments: Iterable[DriveAssessment]) -> str:
    verdicts = {assessment.verdict for assessment in assessments}
    if IN_SCOPE in verdicts:
        return IN_SCOPE
    if UNKNOWN in verdicts or not verdicts:
        return UNKNOWN
    return OUT_OF_SCOPE
