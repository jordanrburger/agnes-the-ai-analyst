from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from app.services.improvement_waiting import one_count_on

logger = logging.getLogger(__name__)

KIND = "metric_owner"
TARGET_TYPE = "metric"
GOVERNANCE_OFF = "Metric governance is off"
NOTHING_LEFT = "Nothing left"
NOT_YOURS = "You no longer own this metric"


def event_key(metric_id: str) -> str:
    return f"metric_owner:{metric_id}"


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _payload(metric_id: str, waiting: dict[str, Any]) -> dict[str, Any]:
    total = waiting["findings"] + waiting.get("fixes", 0) + waiting["reports"]
    parts = []
    if waiting["findings"]:
        parts.append(_plural(waiting["findings"], "proposed change", "proposed changes"))
    if waiting.get("fixes"):
        parts.append(_plural(waiting["fixes"], "fix to make", "fixes to make"))
    if waiting["reports"]:
        parts.append(_plural(waiting["reports"], "report of a wrong answer", "reports of a wrong answer"))
    verb = "waits" if total == 1 else "wait"
    if one_count_on():
        title, body = str(waiting["name"])[:200], f"{' · '.join(parts)} {verb} on you" if parts else None
    else:
        title, body = f"{waiting['name']}: {_plural(total, 'thing', 'things')} {verb} on you"[:200], " · ".join(parts)
    return {
        "kind": KIND,
        "event_key": event_key(metric_id),
        "title": title,
        "body": body,
        "url": f"/metric-catalog/{quote(metric_id, safe='/')}",
        "target_type": TARGET_TYPE,
        "target_id": metric_id,
    }


def _close(user_id: str, metric_id: str, resolution: str) -> None:
    from src.repositories import notifications_inbox_repo, rolling_notification_counts_repo

    notifications_inbox_repo().resolve_for_user(user_id, event_key(metric_id), resolution)
    rolling_notification_counts_repo().set(user_id, event_key(metric_id), 0)


def refresh_metric_ids() -> int:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo
    from src.semantic.annotation_review import TARGET_KIND
    from src.semantic.metric_owner_routes import finding_metric_id, metric_id_for_finding

    proposals = improvement_proposals_repo()
    models: dict[str, Any] = {}
    changed = 0
    for proposal in proposals.open_for_target_kind(TARGET_KIND, reader=MemoryReader.organisation()):
        payload = proposal.get("payload") or {}
        current = metric_id_for_finding(payload, models)
        if current != finding_metric_id(payload) and proposals.set_payload_value(proposal["id"], "metric_id", current):
            changed += 1
    return changed


def run_metric_owner_notifications() -> dict[str, Any]:
    from app.services.rolling_notify import announce_count
    from src.repositories import admin_queue_items_repo, notifications_inbox_repo
    from src.semantic.metric_owner_routes import governance_on, live_owners

    open_items = notifications_inbox_repo().open_target_pairs(KIND, TARGET_TYPE)
    if not governance_on():
        for user_id, metric_id in open_items:
            _close(user_id, metric_id, GOVERNANCE_OFF)
        return {"status": "governance_off", "closed": len(open_items)}
    refreshed = refresh_metric_ids()
    owners = live_owners()
    for user_id, metric_id in open_items:
        if owners.get(metric_id) != user_id:
            _close(user_id, metric_id, NOT_YOURS)
    waiting = admin_queue_items_repo().owner_waiting_counts(list(owners))
    announced = 0
    for metric_id, owner_id in owners.items():
        counts = waiting.get(metric_id) or {"name": metric_id, "findings": 0, "fixes": 0, "reports": 0}
        total = counts["findings"] + counts["fixes"] + counts["reports"]
        if total == 0 and (owner_id, metric_id) not in open_items:
            continue
        if announce_count(owner_id, _payload(metric_id, counts), total, resolution=NOTHING_LEFT):
            announced += 1
    return {"status": "ok", "owners": len(set(owners.values())), "announced": announced, "refreshed": refreshed}
