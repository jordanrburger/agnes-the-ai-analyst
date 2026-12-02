from __future__ import annotations

from collections.abc import Collection, Mapping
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


def announce_to_admins(
    payload: Mapping[str, Any], admin_ids: list[str], *, only: Collection[str] | None = None
) -> list[str]:
    from app.notifications import inbox_envelope, publish_notification
    from src.repositories import notifications_inbox_repo

    envelope = inbox_envelope(dict(payload))
    if envelope is None:
        return []
    inbox = notifications_inbox_repo()
    announced = []
    for user_id in admin_ids if only is None else [a for a in admin_ids if a in only]:
        if inbox.upsert_rolling(user_id=user_id, rearm=False, **envelope):
            publish_notification(user_id, {**payload, **envelope}, inbox=False)
            announced.append(user_id)
    inbox.resolve_except(envelope["event_key"], admin_ids, "You are no longer an admin")
    return announced
