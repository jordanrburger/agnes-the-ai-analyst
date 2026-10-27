from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def announce_count(
    user_id: str, payload: Mapping[str, Any], count: int, *, resolution: str, armed_by: int | None = None
) -> bool:
    from src.repositories import notifications_inbox_repo, rolling_notification_counts_repo

    event_key = str(payload["event_key"])
    counts = rolling_notification_counts_repo()
    inbox = notifications_inbox_repo()
    if count <= 0:
        inbox.resolve_for_user(user_id, event_key, resolution)
        counts.set(user_id, event_key, 0)
        return False
    tracked = count if armed_by is None else armed_by
    previous = counts.get(user_id, event_key)
    announced = inbox.upsert_rolling(
        user_id=user_id,
        kind=str(payload["kind"]),
        title=str(payload["title"]),
        event_key=event_key,
        rearm=tracked > previous,
        body=payload.get("body"),
        url=payload.get("url"),
        target_type=payload.get("target_type"),
        target_id=payload.get("target_id"),
    )
    counts.set(user_id, event_key, tracked)
    if announced:
        from app.notifications import publish_notification

        publish_notification(user_id, dict(payload), inbox=False)
    return announced
