from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)


def _url(request: dict[str, Any]) -> str:
    return f"/decisions/requests/{request['id']}"


def _send(user_ids: Iterable[str | None], request: dict[str, Any], kind: str, title: str, suffix: str) -> None:
    try:
        from app.notifications import publish_notification

        for user_id in sorted({u for u in user_ids if u}):
            publish_notification(
                user_id,
                {
                    "kind": kind,
                    "title": title[:200],
                    "event_key": f"decision_request:{request['id']}:{suffix}",
                    "url": _url(request),
                    "target_type": "decision_request",
                    "target_id": request["id"],
                },
            )
    except Exception:
        logger.warning("decision request notification dropped for %s", request.get("id"), exc_info=True)


def _settle(request: dict[str, Any], suffix: str, resolution: str) -> None:
    try:
        from app.notifications import resolve_notifications

        resolve_notifications(f"decision_request:{request['id']}:{suffix}", resolution)
    except Exception:
        logger.warning("decision request notification resolve failed for %s", request.get("id"), exc_info=True)


def routed(request: dict[str, Any], owner_ids: Iterable[str], actor_id: str | None) -> None:
    recipients = set(owner_ids) - {actor_id}
    _send(recipients, request, "decision_request_routed", f"A decision is needed: {request['question']}", "routed")


def draft(request: dict[str, Any]) -> None:
    _send(
        [request["requested_by"]],
        request,
        "decision_request_draft",
        f"Your agent drafted a decision request: {request['question']}",
        "draft",
    )


def draft_settled(request: dict[str, Any], resolution: str) -> None:
    _settle(request, "draft", resolution)


def resolved(request: dict[str, Any], decision: dict[str, Any] | None, actor_id: str | None) -> None:
    from src.repositories import decision_requests_repo

    voters = set(decision_requests_repo().voters(request["id"])) | {request["requested_by"]}
    if decision is not None:
        title = f"Decided: {decision['title']}"
        resolution = "Decided"
    else:
        title = f"{request['status'].capitalize()}: {request['question']}"
        resolution = request["status"].capitalize()
    _send(voters - {actor_id}, request, "decision_request_resolved", title, request["status"])
    _settle(request, "routed", resolution)
