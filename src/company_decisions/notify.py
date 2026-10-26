from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)


def _send(user_ids: Iterable[str | None], row: dict[str, Any], kind: str, title: str, suffix: str) -> None:
    try:
        from app.notifications import publish_notification

        for user_id in {u for u in user_ids if u}:
            publish_notification(
                user_id,
                {
                    "kind": kind,
                    "title": title[:200],
                    "event_key": f"decision:{row['id']}:{suffix}",
                    "url": f"/decisions/{row['id']}",
                    "target_type": "company_decision",
                    "target_id": row["id"],
                },
            )
    except Exception:
        logger.warning("decision notification dropped for %s", row.get("id"), exc_info=True)


def confirmation_requested(row: dict[str, Any]) -> None:
    _send(
        [row["decided_by_user_id"]],
        row,
        "decision_confirmation_requested",
        f"Confirm a decision recorded in your name: {row['title']}",
        "confirm",
    )


def settled(row: dict[str, Any], resolution: str) -> None:
    try:
        from app.notifications import resolve_notifications

        resolve_notifications(f"decision:{row['id']}:confirm", resolution)
    except Exception:
        logger.warning("decision notification resolve failed for %s", row.get("id"), exc_info=True)


def rejected(row: dict[str, Any], actor_id: str | None, label: str = "Not confirmed") -> None:
    recipients = {row["decided_by_user_id"], row["recorded_by"]} - {actor_id}
    _send(recipients, row, "decision_rejected", f"{label}: {row['title']}", "rejected")
    settled(row, label)


def retired(row: dict[str, Any], actor_id: str | None) -> None:
    recipients = {row["decided_by_user_id"], row["recorded_by"]} - {actor_id}
    _send(recipients, row, "decision_retired", f"Decision retired: {row['title']}", "retired")


def linked(row: dict[str, Any], request: dict[str, Any], actor_id: str | None, owner_ids: Iterable[str]) -> None:
    _send(
        set(owner_ids) - {actor_id},
        row,
        "decision_linked",
        f"Your decision now answers: {request['question']}",
        f"linked:{request['id']}",
    )
