from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, NamedTuple

from src import disk_guard, disk_guard_config
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

ACTION_WAITING = "job.waiting_for_disk"
ACTION_CLEARED = "job.disk_wait_cleared"
RESOLUTION = "The tables synced again"

_last_alert_at: datetime | None = None
_waits_recorded = 0


class PassMark(NamedTuple):
    waiting: dict[str, dict[str, Any]]
    waits_at_start: int


def waiting_before_pass() -> PassMark | None:
    if not disk_guard.enabled():
        return None
    waits_at_start = _waits_recorded
    try:
        from src.repositories import sync_state_repo

        waiting = {row["table_id"]: row for row in disk_guard.waiting_rows(sync_state_repo().get_all_states())}
        return PassMark(waiting, waits_at_start)
    except Exception:
        logger.exception("disk-guard wait snapshot failed")
        return None


def _audit(action: str, table_id: str, **params: Any) -> None:
    log_safe(
        user_id=None,
        action=action,
        resource=f"table:{table_id}"[:256],
        params={"table": table_id, **params},
        result="success",
        client_kind="scheduler",
    )


def _stamp(repo, rows: list[dict[str, Any]], stamp: datetime) -> None:
    stale = [row["table_id"] for row in rows if "wait_state" in row and disk_guard.alerted_at(row) != stamp]
    repo.merge_wait_state(stale, {disk_guard.ALERTED_AT_KEY: stamp.isoformat()})


def _alert(repo, rows: list[dict[str, Any]], now: datetime) -> None:
    global _last_alert_at
    from app.services.sync_notifier import notify_disk_waiting

    reminder = disk_guard.last_alert(rows, _last_alert_at) is not None
    title, body = disk_guard.alert_text(rows, reminder=reminder)
    notify_disk_waiting(title, body)
    _last_alert_at = now
    _stamp(repo, rows, now)


def _after_pass(before: dict[str, dict[str, Any]]) -> None:
    global _last_alert_at
    from src.repositories import sync_state_repo

    repo = sync_state_repo()
    states = repo.get_all_states()
    waiting = disk_guard.waiting_rows(states)
    waiting_ids = {row["table_id"] for row in waiting}
    by_id = {row["table_id"]: row for row in states}
    for row in waiting:
        if row["table_id"] not in before:
            _audit(ACTION_WAITING, row["table_id"], reason=str(row.get("error") or ""))
    for table_id in before:
        if table_id not in waiting_ids and (by_id.get(table_id) or {}).get("status") == "ok":
            _audit(ACTION_CLEARED, table_id)
    if not waiting:
        _last_alert_at = None
        if before:
            from app.notifications import resolve_notifications
            from app.services.sync_notifier import DISK_WAIT_EVENT_KEY

            resolve_notifications(DISK_WAIT_EVENT_KEY, RESOLUTION)
        return
    now = datetime.now(UTC)
    if disk_guard.alert_due(waiting, now, disk_guard_config.alert_reminder_hours(), _last_alert_at):
        _alert(repo, waiting, now)
        return
    last = disk_guard.last_alert(waiting, _last_alert_at)
    if last is not None:
        _stamp(repo, waiting, last)


def note_wait() -> None:
    global _waits_recorded
    _waits_recorded += 1


def after_pass(mark: PassMark | None) -> None:
    if mark is None or (not mark.waiting and _waits_recorded == mark.waits_at_start):
        return
    try:
        _after_pass(mark.waiting)
    except Exception:
        logger.exception("disk-guard wait alert failed")
