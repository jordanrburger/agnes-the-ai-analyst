from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

WORKING_DAY = timedelta(days=1)
_WEEKEND_FROM = 5
_MAX_DAYS = 3660


def zone_of(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo((name or "").strip() or "UTC")
    except (KeyError, ValueError, OSError):
        return ZoneInfo("UTC")


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC) if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _midnight(day: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def _is_working_day(day: date) -> bool:
    return day.weekday() < _WEEKEND_FROM


def _segment_end(cursor: datetime, zone: ZoneInfo) -> datetime:
    local_day = cursor.astimezone(zone).date()
    return _midnight(local_day + timedelta(days=1), zone)


def add_working_time(start: datetime, amount: timedelta, zone: ZoneInfo) -> datetime:
    cursor = _utc(start)
    remaining = max(amount, timedelta(0))
    for _ in range(_MAX_DAYS):
        end = _segment_end(cursor, zone)
        if not _is_working_day(cursor.astimezone(zone).date()):
            cursor = end
            continue
        available = end - cursor
        if remaining <= available:
            return cursor + remaining
        remaining -= available
        cursor = end
    return cursor


def working_time(start: datetime, end: datetime, zone: ZoneInfo) -> timedelta:
    cursor = _utc(start)
    stop = _utc(end)
    total = timedelta(0)
    for _ in range(_MAX_DAYS):
        if cursor >= stop:
            break
        segment_end = min(_segment_end(cursor, zone), stop)
        if _is_working_day(cursor.astimezone(zone).date()):
            total += segment_end - cursor
        cursor = segment_end
    return total
