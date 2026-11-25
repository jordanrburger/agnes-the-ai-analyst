from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from src.agent_tasks.commands import TaskRefusal
from src.agent_tasks.working_days import zone_of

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


class ScheduleNotConvertible(ValueError):
    pass


_LEAP_AND_COMMON_YEARS = (2024, 2025)


def _shift_clock(hour: int, minute: int, source: ZoneInfo, target: ZoneInfo, today: datetime) -> tuple[int, int] | None:
    if hour > 23 or minute > 59:
        return None
    moment = datetime.combine(today.date(), time(hour, minute), tzinfo=source).astimezone(target)
    return moment.hour, moment.minute


def _day_shift(hour: int, minute: int, source: ZoneInfo, target: ZoneInfo, today: datetime) -> int:
    moment = datetime.combine(today.date(), time(hour, minute), tzinfo=source).astimezone(target)
    return (moment.date() - today.date()).days


def _render_field(values: set[int], lo: int, hi: int) -> str:
    if values == set(range(lo, hi + 1)):
        return "*"
    ordered = sorted(values)
    runs: list[list[int]] = [[ordered[0], ordered[0]]]
    for value in ordered[1:]:
        if value == runs[-1][1] + 1:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    parts: list[str] = []
    for start, end in runs:
        if end - start >= 2:
            parts.append(f"{start}-{end}")
        else:
            parts.extend(str(v) for v in range(start, end + 1))
    return ",".join(parts)


def _render_weekdays(values: set[int]) -> str:
    if values == set(range(7)):
        return "*"
    if values == set(range(1, 6)):
        return "1-5"
    return ",".join(str(v) for v in sorted(values))


def _shift_weekdays(spec: str, delta: int) -> str:
    from src.scheduler import _parse_cron_field

    if spec == "*":
        return spec
    values = _parse_cron_field(spec, 0, 7)
    if values is None:
        return spec
    return _render_weekdays({(v % 7 + delta) % 7 for v in values})


def _valid_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _shift_month_days(dom: str, month: str, delta: int, why: str) -> tuple[str, str]:
    from src.scheduler import _parse_cron_field

    if dom == "*" and month == "*":
        return dom, month
    days = _parse_cron_field(dom, 1, 31)
    months = _parse_cron_field(month, 1, 12)
    if days is None or months is None:
        return dom, month
    targets: dict[int, set[tuple[int, int]]] = {}
    for year in _LEAP_AND_COMMON_YEARS:
        fired = [day for day in (_valid_date(year, m, d) for m in months for d in days) if day is not None]
        moved = [day + timedelta(days=delta) for day in fired]
        targets[year] = {(day.month, day.day) for day in moved}
    new_days = {d for pairs in targets.values() for _, d in pairs}
    new_months = {m for pairs in targets.values() for m, _ in pairs}
    if not new_days:
        return dom, month
    for year, pairs in targets.items():
        expressed = {(m, d) for m in new_months for d in new_days if _valid_date(year, m, d)}
        if expressed != pairs:
            raise ScheduleNotConvertible(why)
    empty_months = {
        m for m in range(1, 13) if not any(_valid_date(y, m, d) for y in _LEAP_AND_COMMON_YEARS for d in new_days)
    }
    return _render_field(new_days, 1, 31), _render_field(new_months | empty_months, 1, 12)


def _convert_cron(cron: re.Match[str], raw: str, source: ZoneInfo, target: ZoneInfo, today: datetime) -> str:
    minute, hour, dom, month, dow = (cron.group(i) for i in range(1, 6))
    shifted = _shift_clock(int(hour), int(minute), source, target, today)
    if shifted is None:
        return raw
    delta = _day_shift(int(hour), int(minute), source, target, today)
    if delta:
        side = "the day before" if delta < 0 else "the day after"
        why = (
            f"'{raw}' runs at {int(hour):02d}:{int(minute):02d} {source.key}, which is {side} in {target.key}, "
            f"and the dates it runs on cannot be written as one {target.key} cron because months differ in length; "
            f"choose a time that stays on the same date in {target.key}, or a day of the month from 2 to 27 "
            "with every month"
        )
        dom, month = _shift_month_days(dom, month, delta, why)
        dow = _shift_weekdays(dow, delta)
    return f"cron {shifted[1]} {shifted[0]} {dom} {month} {dow}"


def _convert_schedule(schedule: str, source: ZoneInfo, target: ZoneInfo, now: datetime) -> str:
    raw = " ".join(str(schedule or "").split())
    today = now.astimezone(source)
    daily = _DAILY.match(raw)
    if daily:
        times = []
        for part in daily.group(1).replace(" ", "").split(","):
            match = re.fullmatch(r"(\d{1,2}):(\d{2})", part)
            if not match:
                return raw
            shifted = _shift_clock(int(match.group(1)), int(match.group(2)), source, target, today)
            if shifted is None:
                return raw
            times.append(f"{shifted[0]:02d}:{shifted[1]:02d}")
        return "daily " + ",".join(times)
    cron = _CRON.match(raw)
    if cron and cron.group(1).isdigit() and cron.group(2).isdigit():
        return _convert_cron(cron, raw, source, target, today)
    return raw


def schedule_to_utc(schedule: str, zone: ZoneInfo, now: datetime) -> str:
    return _convert_schedule(schedule, zone, ZoneInfo("UTC"), now)


def normalized_schedule(schedule: str, now: datetime) -> str:
    return _convert_schedule(schedule, ZoneInfo("UTC"), ZoneInfo("UTC"), now)


def schedule_to_local_exact(schedule: str, zone: ZoneInfo, now: datetime) -> str:
    return _convert_schedule(schedule, ZoneInfo("UTC"), zone, now)


def schedule_between(schedule: str, source: ZoneInfo, target: ZoneInfo, now: datetime) -> str:
    try:
        return _convert_schedule(schedule, source, target, now)
    except ScheduleNotConvertible:
        return " ".join(str(schedule or "").split())


def schedule_to_local(schedule: str, zone: ZoneInfo, now: datetime) -> str:
    return schedule_between(schedule, ZoneInfo("UTC"), zone, now)


__all__ = [
    "ScheduleNotConvertible",
    "parse_until",
    "schedule_between",
    "schedule_to_local",
    "schedule_to_local_exact",
    "schedule_to_utc",
    "user_timezone",
    "wait_max_days",
    "zone_of",
]
