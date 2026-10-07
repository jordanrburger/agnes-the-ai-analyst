from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

ADMIN_QUEUE_KIND = "admin_queue"
ADMIN_QUEUE_TARGET = "admin_queue"


def queue_event_key(queue_key: str) -> str:
    return f"admin_queue:{queue_key}"


def queue_title(count: int, blurb: str) -> str:
    return f"{count} {blurb}".rstrip(".")


def _decision_queue_keys() -> list[str]:
    from app.web.admin_signals import ZONE_NEEDS_YOU, signals_for_zone

    return [spec.key for spec in signals_for_zone(ZONE_NEEDS_YOU) if spec.severity == "action"]


def _silenced(queue_key: str) -> bool:
    if queue_key != "memory_items":
        return False
    from app.instance_config import get_value

    return not get_value("corporate_memory", "notify_on_new_items", default=True)


def _announce(inbox: Any, recipient_ids: list[str], resolved: Any, *, rearm: bool) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = {
        "kind": ADMIN_QUEUE_KIND,
        "title": queue_title(resolved.count, resolved.signal.blurb),
        "url": resolved.signal.href,
        "event_key": queue_event_key(resolved.key),
        "target_type": ADMIN_QUEUE_TARGET,
        "target_id": resolved.key,
    }
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    for user_id in recipient_ids:
        inserted = inbox.upsert_rolling(user_id=user_id, rearm=rearm, **envelope)
        if inserted or rearm:
            publish_notification(user_id, {**payload, **envelope}, inbox=False)


def run_admin_queue_notifications(payload: dict | None = None) -> dict[str, Any]:
    from app.notifications import admin_recipients
    from app.services.admin_dashboard import resolve_waiting_decisions
    from src.repositories import admin_queue_notification_state_repo, notifications_inbox_repo, use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    inbox = notifications_inbox_repo()
    state = admin_queue_notification_state_repo()
    previous = state.counts()
    recipient_ids = [r["id"] for r in admin_recipients()]
    waiting = {r.key: r for r in resolve_waiting_decisions()}
    report: dict[str, Any] = {}
    for queue_key in _decision_queue_keys():
        resolved = waiting.get(queue_key)
        if resolved is not None and resolved.failed:
            report[queue_key] = "unchecked"
            continue
        silenced = _silenced(queue_key)
        count = 0 if resolved is None or silenced else resolved.count
        last = previous.get(queue_key, 0)
        event_key = queue_event_key(queue_key)
        try:
            if count <= 0:
                inbox.resolve(event_key, "Turned off" if silenced else "Queue cleared")
            else:
                _announce(inbox, recipient_ids, resolved, rearm=count > last)
                inbox.resolve_except(event_key, recipient_ids, "You are no longer an admin")
            baseline = count if count <= 0 else max(count, last)
            if baseline != last or queue_key not in previous:
                state.set_count(queue_key, baseline)
        except Exception:
            logger.exception("admin-queue-notifications: queue %s could not be updated", queue_key)
            report[queue_key] = "failed"
            continue
        report[queue_key] = count
    return {"status": "ok", "recipients": len(recipient_ids), "queues": report}
