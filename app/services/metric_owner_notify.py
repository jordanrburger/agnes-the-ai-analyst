from __future__ import annotations

import logging
from typing import Any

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
    total = waiting["findings"] + waiting["reports"]
    parts = []
    if waiting["findings"]:
        parts.append(_plural(waiting["findings"], "proposed change", "proposed changes"))
    if waiting["reports"]:
        parts.append(_plural(waiting["reports"], "report of a wrong answer", "reports of a wrong answer"))
    verb = "waits" if total == 1 else "wait"
    return {
        "kind": KIND,
        "event_key": event_key(metric_id),
        "title": f"{waiting['name']}: {_plural(total, 'thing', 'things')} {verb} on you"[:200],
        "body": " · ".join(parts),
        "url": f"/metric-catalog/{metric_id}",
        "target_type": TARGET_TYPE,
        "target_id": metric_id,
    }


def _close(user_id: str, metric_id: str, resolution: str) -> None:
    from src.repositories import notifications_inbox_repo, rolling_notification_counts_repo

    notifications_inbox_repo().resolve_for_user(user_id, event_key(metric_id), resolution)
    rolling_notification_counts_repo().set(user_id, event_key(metric_id), 0)


def backfill_metric_ids() -> int:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, semantic_model_repo
    from src.semantic.addresses import AddressError, parse_address
    from src.semantic.annotation_review import TARGET_KIND
    from src.semantic.metric_owner_routes import metric_id_for_address

    proposals = improvement_proposals_repo()
    models = semantic_model_repo()
    filled = 0
    for proposal in proposals.open_missing_payload_key(
        target_kind=TARGET_KIND, key="metric_id", reader=MemoryReader.organisation()
    ):
        payload = proposal.get("payload") or {}
        metric_id = None
        try:
            row = models.get(str(payload.get("model_id") or ""))
            if row is not None:
                metric_id = metric_id_for_address(row, parse_address(str(payload.get("address") or "")))
        except AddressError:
            metric_id = None
        if proposals.fill_payload_value(proposal["id"], "metric_id", metric_id):
            filled += 1
    return filled


def run_metric_owner_notifications() -> dict[str, Any]:
    from app.services.rolling_notify import announce_count
    from src.repositories import admin_queue_items_repo, notifications_inbox_repo
    from src.semantic.metric_owner_routes import governance_on, live_owners

    open_items = notifications_inbox_repo().open_target_pairs(KIND, TARGET_TYPE)
    if not governance_on():
        for user_id, metric_id in open_items:
            _close(user_id, metric_id, GOVERNANCE_OFF)
        return {"status": "governance_off", "closed": len(open_items)}
    backfilled = backfill_metric_ids()
    owners = live_owners()
    for user_id, metric_id in open_items:
        if owners.get(metric_id) != user_id:
            _close(user_id, metric_id, NOT_YOURS)
    waiting = admin_queue_items_repo().owner_waiting_counts(list(owners))
    announced = 0
    for metric_id, owner_id in owners.items():
        counts = waiting.get(metric_id) or {"name": metric_id, "findings": 0, "reports": 0}
        total = counts["findings"] + counts["reports"]
        if total == 0 and (owner_id, metric_id) not in open_items:
            continue
        if announce_count(owner_id, _payload(metric_id, counts), total, resolution=NOTHING_LEFT):
            announced += 1
    return {"status": "ok", "owners": len(set(owners.values())), "announced": announced, "backfilled": backfilled}
