from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

JOB_KIND = "sharepoint-crawl-watch"
OVERDUE_KIND = "sharepoint_crawl_overdue"
CONNECTION_TARGET = "source_connection"
SCHEDULE_TARGET = "extraction_schedule"
SCHEDULE_EVENT_KEY = "sharepoint_crawl_overdue:schedule"
OVERDUE_HOURS_DEFAULT = 24
OVERDUE_HOURS_MIN = 1
OVERDUE_HOURS_MAX = 720
FLEET_URL = "/admin/extraction"
SCHEDULE_URL = "/admin/server-config"


def connection_event_key(connection_id: str) -> str:
    return f"sharepoint_crawl_overdue:connection:{connection_id}"


def overdue_hours() -> int:
    from app.instance_config import get_value

    value = get_value("extraction", "crawl_overdue_alert_hours", default=OVERDUE_HOURS_DEFAULT)
    try:
        hours = int(value)
    except (TypeError, ValueError):
        return OVERDUE_HOURS_DEFAULT
    return hours if OVERDUE_HOURS_MIN <= hours <= OVERDUE_HOURS_MAX else OVERDUE_HOURS_DEFAULT


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _last_crawl_at(run: dict | None) -> datetime | None:
    if not run:
        return None
    return _aware(run.get("finished_at")) or _aware(run.get("started_at"))


def crawl_due_at(schedule: str, last_crawl_at: datetime | None, created_at: datetime | None) -> datetime | None:
    from src.scheduler import next_due_at

    if last_crawl_at is None:
        return created_at
    if schedule.strip().lower() == "on_change":
        return last_crawl_at
    return next_due_at(schedule, last_crawl_at.isoformat(), now=last_crawl_at)


def _ago(moment: datetime, now: datetime) -> str:
    hours = int((now - moment).total_seconds() // 3600)
    if hours < 48:
        return f"{hours} hours ago"
    return f"{hours // 24} days ago"


def _connection_alert(row: dict, last_crawl_at: datetime | None, due_at: datetime, now: datetime) -> dict:
    name = row.get("name") or row["id"]
    if last_crawl_at is None:
        body = f"No crawl has completed since it was connected {_ago(due_at, now)}."
    else:
        body = f"Last completed crawl {_ago(last_crawl_at, now)}; one was due {_ago(due_at, now)}."
    return {
        "kind": OVERDUE_KIND,
        "title": f"SharePoint crawl overdue: {name}",
        "body": body,
        "url": FLEET_URL,
        "event_key": connection_event_key(str(row["id"])),
        "target_type": CONNECTION_TARGET,
        "target_id": str(row["id"]),
    }


def _schedule_alert(schedule: str) -> dict:
    if schedule:
        body = f"extraction.schedule {schedule!r} is not a valid cadence, so no connection is crawled on a schedule."
    else:
        body = "extraction.schedule is empty, so no connection is crawled on a schedule."
    return {
        "kind": OVERDUE_KIND,
        "title": "SharePoint crawls are not scheduled",
        "body": body,
        "url": SCHEDULE_URL,
        "event_key": SCHEDULE_EVENT_KEY,
        "target_type": SCHEDULE_TARGET,
        "target_id": "extraction.schedule",
    }


def _raise(inbox: Any, payload: dict, recipient_ids: list[str]) -> bool:
    from app.notifications import inbox_envelope, publish_notification

    envelope = inbox_envelope(payload)
    if envelope is None:
        return False
    announced = False
    for user_id in recipient_ids:
        if inbox.upsert_rolling(user_id=user_id, rearm=False, **envelope):
            publish_notification(user_id, {**payload, **envelope}, inbox=False)
            announced = True
    inbox.resolve_except(envelope["event_key"], recipient_ids, "You are no longer an admin")
    return announced


def _post_alert_webhook(payload: dict) -> None:
    from app.services.sync_notifier import _alert_webhook_url
    from services.telegram_bot.sender import post_webhook

    url = _alert_webhook_url()
    if url:
        post_webhook(url, {"text": f"Agnes: {payload['title']}. {payload['body']}"})


def _resolve_all(inbox: Any, resolution: str) -> None:
    inbox.resolve_target(OVERDUE_KIND, CONNECTION_TARGET, None, resolution)
    inbox.resolve_target(OVERDUE_KIND, SCHEDULE_TARGET, None, resolution)


def run_sharepoint_crawl_watch(payload: dict | None = None) -> dict[str, Any]:
    from app.instance_config import feature_enabled, get_value
    from app.notifications import admin_recipients
    from connectors.sharepoint.crawler import CRAWL_SCHEDULE_INSTANCE, CRAWL_SCHEDULE_OFF, resolve_crawl_schedule
    from src.repositories import extraction_runs_repo, notifications_inbox_repo, source_connections_repo, use_pg
    from src.scheduler import is_valid_schedule

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    inbox = notifications_inbox_repo()
    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        _resolve_all(inbox, "SharePoint is turned off")
        return {"status": "skipped", "reason": "sharepoint_disabled"}
    recipient_ids = [r["id"] for r in admin_recipients()]
    if not recipient_ids:
        logger.warning("sharepoint-crawl-watch: no admin recipients found, leaving every row as it is")
        return {"status": "skipped", "reason": "no_admin_recipients"}

    connections = source_connections_repo().list(source_type="sharepoint")
    raw = get_value("extraction", "schedule", default="")
    schedule = raw.strip() if isinstance(raw, str) else ""
    if not is_valid_schedule(schedule):
        inbox.resolve_target(OVERDUE_KIND, CONNECTION_TARGET, None, "Covered by the missing schedule")
        if connections:
            alert = _schedule_alert(schedule)
            if _raise(inbox, alert, recipient_ids):
                _post_alert_webhook(alert)
        else:
            inbox.resolve(SCHEDULE_EVENT_KEY, "No SharePoint connections")
        return {"status": "ok", "schedule": "missing", "overdue": []}
    inbox.resolve(SCHEDULE_EVENT_KEY, "Schedule set")

    now = datetime.now(UTC)
    grace = timedelta(hours=overdue_hours())
    runs = extraction_runs_repo()
    overdue: list[str] = []
    watched: set[str] = set()
    for row in connections:
        connection_id = str(row["id"])
        try:
            own, _source = resolve_crawl_schedule(row)
            if own == CRAWL_SCHEDULE_OFF:
                continue
            watched.add(connection_id)
            effective = schedule if own == CRAWL_SCHEDULE_INSTANCE else own
            last_crawl_at = _last_crawl_at(runs.last_completed(connection_id))
            due_at = crawl_due_at(effective, last_crawl_at, _aware(row.get("created_at")))
            if due_at is None or now - due_at <= grace:
                inbox.resolve(connection_event_key(connection_id), "Crawled")
                continue
            overdue.append(connection_id)
            alert = _connection_alert(row, last_crawl_at, due_at, now)
            if _raise(inbox, alert, recipient_ids):
                _post_alert_webhook(alert)
        except Exception:
            logger.exception("sharepoint-crawl-watch: connection %s could not be checked", connection_id)

    for stored in inbox.open_target_rows(OVERDUE_KIND, CONNECTION_TARGET):
        if str(stored["target_id"]) not in watched:
            inbox.resolve(connection_event_key(str(stored["target_id"])), "No longer crawled on a schedule")
    return {"status": "ok", "schedule": schedule, "overdue": overdue}
