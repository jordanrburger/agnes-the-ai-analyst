from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import HTTPException

from src.monitoring.schemas import MonitoringRefused

logger = logging.getLogger(__name__)

KIND = "monitoring_finding"
PREFIX = "monitoring:"
TRACKING_PREFIX = "monitoring-revision:"
TITLE = "A monitored indicator needs attention"
BODY = "Open your indicators to review the current assessment."


def _event_key(set_id: str, finding_id: str) -> str:
    return f"{PREFIX}{set_id}:{finding_id}"


def _followed(repo, user_id: str, finding: dict) -> bool:
    selection = repo.selection(user_id)
    return finding["set_id"] in selection["set_ids"] or finding["indicator_id"] in selection["indicator_ids"]


def _authorized(user_id: str, finding_id: str) -> bool:
    from app.services.monitoring import _finding
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    if not user or not user.get("active", True) or (user.get("kind") or "human") != "human":
        return False
    try:
        _finding(finding_id, user)
    except (HTTPException, MonitoringRefused):
        return False
    return True


def _reconcile_one(user_id: str, set_id: str, finding_id: str) -> bool:
    from app.notifications import publish_notification
    from src.repositories import monitoring_repo, notifications_inbox_repo, rolling_notification_counts_repo

    repo = monitoring_repo()
    inbox = notifications_inbox_repo()
    counts = rolling_notification_counts_repo()
    key = _event_key(set_id, finding_id)
    tracking_key = f"{TRACKING_PREFIX}{set_id}:{finding_id}"
    with repo.notification_guard(user_id, finding_id):
        finding = repo.get_finding(finding_id)
        if not finding or finding["set_id"] != set_id:
            inbox.resolve_for_user(user_id, key, "Indicator monitoring ended")
            counts.set(user_id, tracking_key, 0)
            return False
        revision = finding["attention_revision"]
        state = repo.finding_state(user_id, finding_id) or {}
        if finding["status"] == "resolved" or state.get("acknowledged_revision", 0) >= revision:
            inbox.resolve_for_user(user_id, key, "Indicator attention handled")
            counts.set(user_id, tracking_key, revision)
            return False
        snoozed_until = state.get("snoozed_until")
        if (
            state.get("snoozed_revision") == revision
            and snoozed_until is not None
            and snoozed_until > datetime.now(UTC)
        ):
            inbox.resolve_for_user(user_id, key, "Indicator attention snoozed")
            counts.set(user_id, tracking_key, 0)
            return False
        if not _followed(repo, user_id, finding) or not _authorized(user_id, finding_id):
            inbox.resolve_for_user(user_id, key, "Indicator attention unavailable")
            counts.set(user_id, tracking_key, 0)
            return False
        if revision <= counts.get(user_id, tracking_key):
            return False
        payload = {
            "kind": KIND,
            "title": TITLE,
            "body": BODY,
            "event_key": key,
            "url": f"/dashboard?monitoring_finding={finding_id}",
            "target_type": "monitoring_finding",
            "target_id": finding_id,
        }
        announced = inbox.upsert_rolling(user_id=user_id, rearm=True, **payload)
        counts.set(user_id, tracking_key, revision)
        if announced:
            publish_notification(user_id, payload, inbox=False)
        return announced


def reconcile_set(set_id: str) -> int:
    from src.repositories import monitoring_repo, rolling_notification_counts_repo, use_pg

    if not use_pg():
        return 0
    repo = monitoring_repo()
    followers = repo.followers(set_id)
    pairs = {(uid, finding["id"]) for uid in followers for finding in repo.list_findings(set_id=set_id)}
    prefix = f"{TRACKING_PREFIX}{set_id}:"
    pairs.update(
        (row["user_id"], row["event_key"][len(prefix) :])
        for row in rolling_notification_counts_repo().keys_with_prefix(prefix)
    )
    return sum(_reconcile_one(uid, set_id, finding_id) for uid, finding_id in sorted(pairs))


def reconcile_user(user_id: str) -> int:
    from src.repositories import monitoring_repo, rolling_notification_counts_repo, use_pg

    if not use_pg():
        return 0
    repo = monitoring_repo()
    ids = set(repo.selected_set_ids(user_id))
    ids.update(
        row["event_key"].split(":", 2)[1]
        for row in rolling_notification_counts_repo().keys_with_prefix(TRACKING_PREFIX)
        if row["user_id"] == user_id
    )
    count = 0
    for set_id in sorted(ids):
        pairs = {finding["id"] for finding in repo.list_findings(set_id=set_id)}
        prefix = f"{TRACKING_PREFIX}{set_id}:"
        pairs.update(
            row["event_key"][len(prefix) :]
            for row in rolling_notification_counts_repo().keys_with_prefix(prefix)
            if row["user_id"] == user_id
        )
        count += sum(_reconcile_one(user_id, set_id, finding_id) for finding_id in sorted(pairs))
    return count


def reconcile_all() -> int:
    from src.repositories import monitoring_repo, rolling_notification_counts_repo, use_pg

    if not use_pg():
        return 0
    ids = {row["id"] for row in monitoring_repo().list_sets()}
    ids.update(
        row["event_key"].split(":", 2)[1]
        for row in rolling_notification_counts_repo().keys_with_prefix(TRACKING_PREFIX)
    )
    return sum(reconcile_set(set_id) for set_id in sorted(ids))


def reconcile_safely(*, set_id: str | None = None, user_id: str | None = None) -> int:
    try:
        if set_id is not None and user_id is not None:
            raise ValueError("Choose one monitoring notification scope")
        if set_id is not None:
            return reconcile_set(set_id)
        if user_id is not None:
            return reconcile_user(user_id)
        return reconcile_all()
    except Exception:
        logger.exception("Could not reconcile monitoring Inbox notifications")
        return 0
