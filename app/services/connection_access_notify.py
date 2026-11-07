from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from src.notification_wording import person_name, row_body

logger = logging.getLogger(__name__)

REQUEST_KIND = "connection_access_request"
DECISION_KIND = "connection_access_decision"
TARGET = "connection_access_request"


def _request_body(requester: dict[str, Any], group: dict[str, Any] | None) -> str:
    grant = f"Approve adds them to “{group['name']}”" if group else "No group has access yet"
    return row_body("Wants access", person_name(requester), grant)


def notify_admins(request: dict[str, Any], source_name: str, requester: dict[str, Any]) -> None:
    from app.notifications import admin_recipients, publish_notification
    from app.services.chat_connections import granting_groups

    groups = granting_groups(request["source_id"], str(requester["id"]))
    payload = {
        "kind": REQUEST_KIND,
        "title": source_name,
        "body": _request_body(requester, groups[0] if groups else None),
        "url": f"/admin/mcp-sources/{quote(request['source_id'], safe='')}",
        "event_key": f"{REQUEST_KIND}:{request['id']}",
        "target_type": TARGET,
        "target_id": request["id"],
    }
    for admin in admin_recipients():
        try:
            publish_notification(str(admin["id"]), payload)
        except Exception:
            logger.warning("connection access request notice failed for %s", admin["id"], exc_info=True)


def resolve_admin_notices(request: dict[str, Any], resolution: str, actor_id: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(REQUEST_KIND, TARGET, request["id"], resolution, by_user_id=actor_id)


def _return_url(request: dict[str, Any]) -> str:
    from app.services.per_user_connections import library_connection_href

    if request.get("session_id"):
        from app.services.chat_connections import conversation_path

        return conversation_path(str(request["session_id"]))
    return library_connection_href(request["source_id"])


def notify_requester(request: dict[str, Any], source_name: str, approved: bool) -> None:
    from app.notifications import publish_notification

    payload = {
        "kind": DECISION_KIND,
        "title": source_name,
        "body": "Approved · you can connect it now" if approved else "Declined · ask an admin if you still need it",
        "url": _return_url(request),
        "event_key": f"{DECISION_KIND}:{request['id']}",
        "target_type": TARGET,
        "target_id": request["id"],
    }
    try:
        publish_notification(str(request["requested_by"]), payload)
    except Exception:
        logger.warning("connection access decision notice failed for %s", request["id"], exc_info=True)
