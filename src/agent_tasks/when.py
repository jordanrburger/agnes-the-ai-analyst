from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from src.agent_tasks.commands import TaskRefusal

logger = logging.getLogger(__name__)

DEFAULT_WAIT_MAX_DAYS = 30
DEFAULT_TIME = time(9, 0)
MIN_LEAD = timedelta(minutes=1)

_UNITS = {
    "m": "minutes",
    "min": "minutes",
    "mins": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "h": "hours",
    "hr": "hours",
    "hrs": "hours",
    "hour": "hours",
    "hours": "hours",
    "d": "days",
    "day": "days",
    "days": "days",
}
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_RELATIVE = re.compile(r"^(?:in\s+)?(\d{1,4})\s*([a-z]+)$")
_CLOCK = re.compile(r"^(?:(today|tomorrow)\s*)?(?:at\s+)?(\d{1,2}):(\d{2})$")
_DAY_ONLY = re.compile(r"^(today|tomorrow)$")
_WEEKDAY = re.compile(r"^(?:next\s+)?(mon|tue|wed|thu|fri|sat|sun)[a-z]*(?:\s+(?:at\s+)?(\d{1,2}):(\d{2}))?$")


def user_timezone(user_id: str) -> str:
    from src.personal_agent.settings import instance_timezone, valid_timezone

    try:
        from src.repositories import personal_agent_settings_repo

        own = (personal_agent_settings_repo().get(user_id) or {}).get("timezone")
        if valid_timezone(own):
            return str(own).strip()
    except Exception:
        logger.warning("agent task: could not read the time zone of %s", user_id, exc_info=True)
    return instance_timezone()


def wait_max_days() -> int:
    from app.instance_config import get_value
    from src.agent_tasks.settings import _positive_int

    return _positive_int(get_value("autonomous_agent", "task_wait_max_days", default=None), DEFAULT_WAIT_MAX_DAYS)


def _clock(hour: str, minute: str) -> time:
    h, m = int(hour), int(minute)
    if h > 23 or m > 59:
        raise TaskRefusal(422, "until_invalid")
    return time(h, m)


def _iso(text: str, zone: ZoneInfo) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(UTC)


def _at(day: datetime, at: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day.date(), at, tzinfo=zone).astimezone(UTC)


def parse_until(text: str, zone: ZoneInfo, now: datetime) -> datetime:
    raw = " ".join(str(text or "").split())
    if not raw:
        raise TaskRefusal(422, "until_required")
    local_now = now.astimezone(zone)
    lowered = raw.lower()
    when = _iso(raw, zone)
    if when is None:
        relative = _RELATIVE.match(lowered)
        clock = _CLOCK.match(lowered)
        day_only = _DAY_ONLY.match(lowered)
        weekday = _WEEKDAY.match(lowered)
        if relative and relative.group(2) in _UNITS:
            when = now + timedelta(**{_UNITS[relative.group(2)]: int(relative.group(1))})
        elif clock:
            at = _clock(clock.group(2), clock.group(3))
            day = local_now + timedelta(days=1) if clock.group(1) == "tomorrow" else local_now
            when = _at(day, at, zone)
            if clock.group(1) is None and when <= now:
                when = _at(local_now + timedelta(days=1), at, zone)
        elif day_only:
            day = local_now + timedelta(days=1) if day_only.group(1) == "tomorrow" else local_now
            when = _at(day, DEFAULT_TIME, zone)
        elif weekday:
            wanted = _WEEKDAYS.index(weekday.group(1))
            ahead = (wanted - local_now.weekday()) % 7 or 7
            at = _clock(weekday.group(2), weekday.group(3)) if weekday.group(2) else DEFAULT_TIME
            when = _at(local_now + timedelta(days=ahead), at, zone)
        else:
            raise TaskRefusal(422, "until_invalid")
    if when < now + MIN_LEAD:
        raise TaskRefusal(422, "until_in_past")
    if when > now + timedelta(days=wait_max_days()):
        raise TaskRefusal(422, "until_too_far")
    return when.replace(microsecond=0)


_DAILY = re.compile(r"^daily\s+([\d:,\s]+)$", re.IGNORECASE)
_CRON = re.compile(r"^cron\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)$", re.IGNORECASE)
