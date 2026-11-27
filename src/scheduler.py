"""
Schedule evaluation for automatic data sync.

Parses sync_schedule strings from table configuration and determines
whether a table is due for synchronization based on its last sync time.

Schedule formats:
    "every 15m"            - every 15 minutes
    "every 1h"             - every hour
    "daily 05:00"          - once per day at 05:00 UTC
    "daily 07:00,13:00,18:00" - multiple times per day (UTC)
    "cron 0 5 7 * *"       - standard 5-field cron, UTC (minute hour
                             day-of-month month day-of-week). Supports
                             ``*``, comma lists (``1,15``), ranges
                             (``9-17``), and steps (``*/15``). day-of-week
                             is 0-6 (0 = Sunday). e.g. ``cron 0 5 * * 1``
                             = 05:00 UTC every Monday.
    "on_change"            - checked every sync cycle; extracted only when
                             the upstream source reports a change (Keboola
                             Storage change detection, see
                             connectors/keboola/change_detection.py).
    "manual"               - never picked up by the cadence sweep; only an
                             explicit ``POST /api/sync/trigger`` with
                             ``tables=[...]`` extracts it.
"""

import logging
import os
import re
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from itertools import pairwise
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

# Pattern: "every 15m", "every 2h"
INTERVAL_PATTERN = re.compile(r"^every (\d{1,9})([mh])$")

# Pattern: "daily 05:00", "daily 17:30", "daily 07:00,13:00,18:00"
DAILY_PATTERN = re.compile(r"^daily ([\d:,]+)$")

# Pattern: "cron <5-field expr>". The explicit ``cron `` prefix
# disambiguates from ``every`` / ``daily`` and avoids parser ambiguity
# with a bare 5-field string.
CRON_PATTERN = re.compile(r"^cron (.+)$")

# (min, max) range per cron field, in field order:
# minute, hour, day-of-month, month, day-of-week.
_CRON_FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))


def parse_interval_minutes(schedule: str) -> int | None:
    """Parse an interval schedule into minutes.

    Args:
        schedule: Schedule string like "every 15m" or "every 1h"

    Returns:
        Interval in minutes, or None if not an interval schedule.
    """
    match = INTERVAL_PATTERN.match(schedule)
    if not match:
        return None
    value = int(match.group(1))
    unit = match.group(2)
    if unit == "h":
        return value * 60
    return value


#: Duration vocabulary for the operator-facing cadence knobs, mapped to
#: minutes. Deliberately wider than the `every Nm|Nh` schedule grammar above:
#: a schedule string is written by this codebase, a duration is typed by a
#: human into instance.yaml, so it accepts the spellings a human reaches for.
_DURATION_UNITS = {
    "": 1,  # a bare number means minutes
    "m": 1,
    "min": 1,
    "mins": 1,
    "minute": 1,
    "minutes": 1,
    "h": 60,
    "hr": 60,
    "hrs": 60,
    "hour": 60,
    "hours": 60,
    "d": 1440,
    "day": 1440,
    "days": 1440,
    "w": 10080,
    "week": 10080,
    "weeks": 10080,
}

# "1 day", "12h", "every 2 weeks", "90". Integers only — "1.5h" is rejected
# rather than rounded, because silently halving a cadence is worse than
# making the operator write "90m".
_DURATION_PATTERN = re.compile(r"^(?:every\s+)?(\d+)\s*([a-z]*)$")


def parse_duration_minutes(value: object) -> int | None:
    """Parse a human duration into minutes, or ``None`` if it is not one.

    Accepts ``"1 day"``, ``"1 week"``, ``"2 weeks"``, ``"12h"``, ``"90m"``,
    ``"30 mins"``, an optional leading ``"every "``, and a bare number —
    which means MINUTES, so a config migrated from an ``*_minutes`` int key
    keeps its cadence instead of silently acquiring a new unit.

    Returns ``None`` for anything else, including ``None`` itself, a bool
    (``True`` is an ``int`` in Python, and "enabled: true" must never read as
    a one-minute cadence), a negative or fractional value, and a compound
    like ``"1 day 2h"``. Callers decide what an unparsable value means —
    :func:`app.instance_config.get_session_analysis_config` falls back to its
    default rather than raising, because this is read on a scheduler tick.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if not isinstance(value, str):
        return None
    match = _DURATION_PATTERN.match(value.strip().lower())
    if not match:
        return None
    unit = _DURATION_UNITS.get(match.group(2))
    if unit is None:
        return None
    try:
        return int(match.group(1)) * unit
    except ValueError:
        # CPython refuses `int()` on a string past `sys.get_int_max_str_digits()`
        # (4300 by default), and an unbounded `\d+` can hand it one — raising on
        # a scheduler tick and out of the admin validator that owes a 422.
        # Caught rather than bounded in the pattern: a literal digit cap would
        # reject a long-but-convertible number that the int spelling of the SAME
        # YAML value still accepts, so quoting a scalar would quietly swap an
        # oversized cadence for the default. Everything convertible reaches the
        # caller's clamp; only what the interpreter itself refuses is unreadable.
        return None


#: Largest-first, so :func:`format_duration_minutes` picks the coarsest unit
#: that divides evenly. Each entry is (minutes, singular, plural).
_DURATION_FORMATS = (
    (10080, "week", "weeks"),
    (1440, "day", "days"),
    (60, "hour", "hours"),
)


def format_duration_minutes(minutes: int) -> str:
    """Render minutes as the words an operator would have typed.

    The inverse of :func:`parse_duration_minutes` for every value it emits,
    so a cadence configured as ``"1 week"`` is displayed as ``1 week`` rather
    than ``10080 min``. A value that does not divide evenly into a coarser
    unit stays in minutes (``90`` -> ``"90 minutes"``); ``0`` is minutes too,
    since every unit divides it and "0 weeks" would be absurd.
    """
    for size, singular, plural in _DURATION_FORMATS:
        if minutes >= size and minutes % size == 0:
            count = minutes // size
            return f"{count} {singular if count == 1 else plural}"
    return f"{minutes} {'minute' if minutes == 1 else 'minutes'}"


def classify_schedule(schedule: str | None) -> str:
    """Refresh mode a table_registry.sync_schedule string expresses.

    'on_change' — check Keboola Storage on every sync cycle, download only
    when the table changed upstream; 'manual' — never on the cadence sweep;
    'always' — empty/None, extracted on every sweep (legacy default);
    'scheduled' — every/daily/cron, extracted whenever due, unconditionally.
    """
    s = (schedule or "").strip().lower()
    if not s:
        return "always"
    if s == "on_change":
        return "on_change"
    if s == "manual":
        return "manual"
    return "scheduled"


#: What the materialized pass runs a row on when its `sync_schedule` is
#: empty — an operator override first, then the OSS-historical default.
MATERIALIZED_DEFAULT_SCHEDULE = "every 1h"

INITIAL_WORKSPACE_SYNC_SCHEDULE_DEFAULT = "daily 03:30"


def initial_workspace_default_schedule() -> str:
    raw = os.environ.get("SCHEDULER_INITIAL_WORKSPACE_SCHEDULE", "").strip()
    if raw and is_valid_schedule(raw):
        return raw
    return INITIAL_WORKSPACE_SYNC_SCHEDULE_DEFAULT


def effective_sync_schedule(row: dict) -> str | None:
    """The schedule the sweep ACTUALLY applies to a registry row.

    A stored `sync_schedule` wins as written. An EMPTY one means two different
    things depending on `query_mode`: a `local` row is extracted on every
    sweep (legacy default, returned as ``None``), while a `materialized` row
    falls back to ``AGNES_DEFAULT_SYNC_SCHEDULE`` or
    :data:`MATERIALIZED_DEFAULT_SCHEDULE` — the one rule
    `app.api.sync._run_materialized_pass` gates on, so the label an admin
    reads and the cadence the pass runs never disagree.
    """
    raw = (row.get("sync_schedule") or "").strip()
    if raw:
        return raw
    if (row.get("query_mode") or "local") == "materialized":
        return os.environ.get("AGNES_DEFAULT_SYNC_SCHEDULE", "").strip() or MATERIALIZED_DEFAULT_SCHEDULE
    return None


def refresh_mode_for_row(row: dict) -> str:
    """`refresh_mode` as every listing surface reports it: `remote` for a
    row that downloads nothing, otherwise :func:`classify_schedule` of the
    row's :func:`effective_sync_schedule`."""
    if (row.get("query_mode") or "local") == "remote":
        return "remote"
    return classify_schedule(effective_sync_schedule(row))


def resolve_zone(tz: str | None) -> ZoneInfo | None:
    if tz is None or not str(tz).strip():
        return None
    try:
        return ZoneInfo(str(tz).strip())
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError(f"unknown time zone: {tz!r}") from None


def is_valid_timezone(tz: str | None) -> bool:
    try:
        return resolve_zone(tz) is not None
    except ValueError:
        return False


def _local_to_utc(day: date, hour: int, minute: int, zone: tzinfo) -> datetime:
    naive = datetime.combine(day, time(hour, minute))
    for step in range(24 * 60):
        probe = naive + timedelta(minutes=step)
        instant = probe.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == probe:
            return instant
    return naive.replace(tzinfo=zone, fold=0).astimezone(UTC)


def _zoned_slots(day: date, times: list[tuple[int, int]], zone: tzinfo) -> list[datetime]:
    return sorted({_local_to_utc(day, hour, minute, zone) for hour, minute in times})


def _is_daily_due_zoned(
    last_sync: datetime,
    now: datetime,
    target_times: list[tuple[int, int]],
    zone: tzinfo,
) -> bool:
    today = now.astimezone(zone).date()
    for slot in _zoned_slots(today, target_times, zone):
        if now >= slot and last_sync < slot:
            return True
    return False


def _cron_day_times(fields: list[set[int]]) -> list[tuple[int, int]]:
    return [(hour, minute) for hour in sorted(fields[1]) for minute in sorted(fields[0])]


def _is_cron_due_zoned(
    last_sync: datetime,
    now: datetime,
    fields: list[set[int]],
    zone: tzinfo,
) -> bool:
    if now <= last_sync:
        return False
    cap = now.replace(second=0, microsecond=0)
    times = _cron_day_times(fields)
    last_day = last_sync.astimezone(zone).date()
    day = cap.astimezone(zone).date()
    for _ in range(8 * 366):
        if _cron_date_matches(day, fields):
            reached = [slot for slot in _zoned_slots(day, times, zone) if slot <= cap]
            if reached:
                return max(reached) > last_sync
        if day <= last_day:
            return False
        day -= timedelta(days=1)
    return False


def _next_daily_occurrence_zoned(after: datetime, times: list[tuple[int, int]], zone: tzinfo) -> datetime | None:
    day = after.astimezone(zone).date()
    for offset in range(3):
        later = [slot for slot in _zoned_slots(day + timedelta(days=offset), times, zone) if slot > after]
        if later:
            return min(later)
    return None


def _next_cron_occurrence_zoned(now: datetime, fields: list[set[int]], zone: tzinfo) -> datetime | None:
    floor = now.replace(second=0, microsecond=0)
    times = _cron_day_times(fields)
    day = floor.astimezone(zone).date()
    for _ in range(8 * 366):
        if _cron_date_matches(day, fields):
            later = [slot for slot in _zoned_slots(day, times, zone) if slot > floor]
            if later:
                return min(later)
        day += timedelta(days=1)
    return None


def is_table_due(
    schedule: str,
    last_sync_iso: str | None,
    now: datetime | None = None,
    tz: str | None = None,
) -> bool:
    """Determine whether a table is due for sync based on its schedule.

    Args:
        schedule: Schedule string from table config (e.g., "every 1h", "daily 05:00")
        last_sync_iso: ISO timestamp of last sync, or None if never synced
        now: Current time (UTC). Defaults to datetime.now(timezone.utc).

    Returns:
        True if the table should be synced now.
    """
    if now is None:
        now = datetime.now(UTC)
    try:
        zone = resolve_zone(tz)
    except ValueError:
        logger.warning("Unknown time zone %r, schedule not due", tz)
        return False

    schedule_norm = (schedule or "").strip().lower()
    if schedule_norm == "manual":
        # Never picked up by the cadence sweep; only an explicit
        # tables=[...] trigger extracts it (that path never calls
        # is_table_due at all).
        return False
    if schedule_norm == "on_change":
        # Checked on every sweep; the actual "did it change" decision is
        # made downstream (Keboola Storage lookup), not here.
        return True

    # Never synced -> always due
    if not last_sync_iso:
        logger.info("Table never synced, marking as due")
        return True

    # Parse last_sync timestamp
    last_sync = _parse_timestamp(last_sync_iso)
    if last_sync is None:
        logger.warning(f"Cannot parse last_sync timestamp: {last_sync_iso}, marking as due")
        return True

    # Ensure timezone-aware comparison
    if last_sync.tzinfo is None:
        last_sync = last_sync.replace(tzinfo=UTC)

    # Check interval schedule: "every Xm" / "every Xh"
    interval_minutes = parse_interval_minutes(schedule)
    if interval_minutes is not None:
        elapsed_minutes = (now - last_sync).total_seconds() / 60
        due = elapsed_minutes >= interval_minutes
        if due:
            logger.debug(f"Interval schedule: {elapsed_minutes:.0f}m elapsed >= {interval_minutes}m interval")
        return due

    # Check daily schedule: "daily HH:MM" or "daily HH:MM,HH:MM,..."
    match = DAILY_PATTERN.match(schedule)
    if match:
        times_str = match.group(1)
        target_times = _parse_daily_times(times_str)
        if not target_times:
            logger.warning(f"Invalid daily schedule times: {schedule}")
            return False
        if zone is not None:
            return _is_daily_due_zoned(last_sync, now, target_times, zone)
        return _is_daily_due(last_sync, now, target_times)

    # Check cron schedule: "cron <minute hour dom month dow>"
    cron_match = CRON_PATTERN.match(schedule)
    if cron_match:
        fields = _parse_cron_fields(cron_match.group(1))
        if fields is None:
            logger.warning(f"Invalid cron schedule: {schedule}")
            return False
        if zone is not None:
            return _is_cron_due_zoned(last_sync, now, fields, zone)
        return _is_cron_due(last_sync, now, fields)

    logger.warning(f"Unknown schedule format: {schedule}")
    return False


def _parse_daily_times(times_str: str) -> list[tuple[int, int]]:
    """Parse comma-separated HH:MM times into list of (hour, minute) tuples."""
    time_pattern = re.compile(r"^(\d{2}):(\d{2})$")
    result = []
    for part in times_str.split(","):
        m = time_pattern.match(part.strip())
        if not m:
            return []
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour > 23 or minute > 59:
            return []
        result.append((hour, minute))
    return result


def _is_daily_due(
    last_sync: datetime,
    now: datetime,
    target_times: list[tuple[int, int]],
) -> bool:
    """Check if a daily schedule is due.

    Supports multiple target times per day. A target time is due when:
    1. Current time is at or past HH:MM today, AND
    2. Last sync was before HH:MM today

    Returns True if ANY of the target times is due.
    """
    for target_hour, target_minute in target_times:
        today_target = now.replace(hour=target_hour, minute=target_minute, second=0, microsecond=0)

        if now >= today_target and last_sync < today_target:
            logger.debug(
                f"Daily schedule: target {target_hour:02d}:{target_minute:02d} UTC, "
                f"last sync {last_sync.isoformat()}, now {now.isoformat()} -> due"
            )
            return True

    return False


def _parse_cron_field(spec: str, lo: int, hi: int) -> set[int] | None:
    """Expand a single cron field into the set of values it matches.

    Supports ``*``, comma lists (``a,b``), ranges (``a-b``), and steps
    (``*/n`` or ``a-b/n``). Returns None if the field is malformed or any
    value falls outside ``[lo, hi]``.
    """
    values: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            return None

        # Optional step: "<base>/<step>"
        step = 1
        if "/" in part:
            base, _, step_str = part.partition("/")
            if not step_str.isdigit():
                return None
            step = int(step_str)
            if step <= 0:
                return None
        else:
            base = part

        # Resolve the base into a [start, end] inclusive span.
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            start_str, _, end_str = base.partition("-")
            if not (start_str.isdigit() and end_str.isdigit()):
                return None
            start, end = int(start_str), int(end_str)
            if start > end:
                return None
        else:
            if not base.isdigit():
                return None
            start = end = int(base)

        if start < lo or end > hi:
            return None

        values.update(range(start, end + 1, step))

    return values or None


def _parse_cron_fields(expr: str) -> list[set[int]] | None:
    """Parse a 5-field cron expression into per-field value sets.

    Field order: minute, hour, day-of-month, month, day-of-week. Returns
    None for any expression that does not have exactly 5 well-formed,
    in-range fields.
    """
    parts = expr.split()
    if len(parts) != len(_CRON_FIELD_RANGES):
        return None
    fields: list[set[int]] = []
    for spec, (lo, hi) in zip(parts, _CRON_FIELD_RANGES):
        values = _parse_cron_field(spec, lo, hi)
        if values is None:
            return None
        fields.append(values)
    return fields


def _cron_date_matches(d: date, fields: list[set[int]]) -> bool:
    """Return True iff date ``d`` matches the cron day-of-month / month /
    day-of-week fields.

    Standard cron day-of-month / day-of-week semantics are NOT OR-combined
    here: both restrictions must hold (the common case has one of them as
    ``*``, which always matches). ``weekday()`` returns 0=Monday..6=Sunday;
    cron uses 0=Sunday..6=Saturday, so we remap with ``(weekday()+1) % 7``.
    """
    _, _, dom_set, month_set, dow_set = fields
    cron_dow = (d.weekday() + 1) % 7
    return d.day in dom_set and d.month in month_set and cron_dow in dow_set


def _next_cron_occurrence(now: datetime, fields: list[set[int]]) -> datetime | None:
    """The first cron occurrence strictly after ``now``.

    The forward twin of :func:`_is_cron_due`'s backward walk, and deliberately
    built from the same two pieces (:func:`_parse_cron_fields`,
    :func:`_cron_date_matches`) so the two cannot disagree about which days a
    schedule matches — a "next run" that named a day the dispatcher would not
    actually fire on is worse than no estimate at all.

    Walks DAYS forward and, on the first matching day, takes the EARLIEST
    in-day (hour, minute) strictly after ``now``. Later days only hold later
    occurrences, so one comparison per day decides — no minute-by-minute scan.

    Bounded to the same 8 years of days, for the same reason: the longest gap
    between two fires of a valid 5-field cron is a Feb-29 schedule at 4 years,
    and 8 absorbs the skipped-century corner. Exhausting the bound returns
    ``None`` rather than a guess.

    DISPLAY ONLY, like everything else :func:`next_due_at` returns —
    :func:`is_table_due` remains the only thing that decides a real dispatch.
    """
    minute_set, hour_set = fields[0], fields[1]
    # Minute resolution: cron never fires on sub-minute boundaries, and the
    # occurrence must be strictly after `now` (a schedule due exactly now has
    # already been claimed by this tick's dispatch).
    floor = now.replace(second=0, microsecond=0)
    day = floor.date()
    for _ in range(8 * 366):
        if _cron_date_matches(day, fields):
            for hour in sorted(hour_set):
                for minute in sorted(minute_set):
                    cand = datetime.combine(day, time(hour, minute), tzinfo=now.tzinfo)
                    if cand > floor:
                        return cand
        day += timedelta(days=1)
    return None


def _next_daily_occurrence(after: datetime, times: list[tuple[int, int]]) -> datetime | None:
    candidates = []
    for hour, minute in times:
        candidate = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= after:
            candidate += timedelta(days=1)
        candidates.append(candidate)
    return min(candidates) if candidates else None


def _is_cron_due(
    last_sync: datetime,
    now: datetime,
    fields: list[set[int]],
) -> bool:
    """Check whether a cron occurrence falls in the half-open window
    ``(last_sync, now]``.

    Mirrors the ``_is_daily_due`` catch-up contract: a missed occurrence
    fires on the next tick after it passed. The search walks DAYS backward
    from ``now``: on the first day matching the date fields it takes the
    latest in-day (hour, minute) candidate that is ``<= now`` and compares
    it against ``last_sync``. Earlier days only hold earlier occurrences,
    so that single comparison decides — no minute-by-minute scan.

    The walk is bounded to 8 years of days. The longest gap between two
    consecutive fires of a valid 5-field cron is a Feb-29 schedule (4
    years; 8 absorbs the skipped-century corner), so the bound cannot skip
    a real occurrence — unlike the previous 32-day minute-walk cap, which
    silently missed e.g. ``cron 0 0 31 * *`` across the Jan 31 → Mar 31
    59-day gap.
    """
    if now <= last_sync:
        return False

    minute_set, hour_set = fields[0], fields[1]
    # Minute resolution: cron never fires on sub-minute boundaries.
    cap = now.replace(second=0, microsecond=0)
    day = cap.date()
    for _ in range(8 * 366):
        if _cron_date_matches(day, fields):
            # Latest candidate on this day that is <= cap. For any day
            # before today the first (max hour, max minute) combo wins
            # immediately; on today the loop skips still-future slots.
            occurrence = None
            for hour in sorted(hour_set, reverse=True):
                for minute in sorted(minute_set, reverse=True):
                    cand = datetime.combine(day, time(hour, minute), tzinfo=now.tzinfo)
                    if cand <= cap:
                        occurrence = cand
                        break
                if occurrence is not None:
                    break
            if occurrence is not None:
                if occurrence > last_sync:
                    logger.debug(
                        "Cron schedule: occurrence at %s in window (%s, %s] -> due",
                        occurrence.isoformat(),
                        last_sync.isoformat(),
                        now.isoformat(),
                    )
                    return True
                # The most recent occurrence predates the window; earlier
                # days are earlier still — nothing new fired.
                return False
        if day <= last_sync.date():
            return False
        day -= timedelta(days=1)
    return False


def _parse_timestamp(iso_string: str) -> datetime | None:
    """Parse an ISO timestamp string, handling various formats.

    Args:
        iso_string: ISO 8601 timestamp string

    Returns:
        datetime object or None if parsing fails
    """
    try:
        # Python 3.11+ fromisoformat handles most formats
        return datetime.fromisoformat(iso_string)
    except (ValueError, TypeError):
        pass

    # Fallback: try common formats
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(iso_string, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue

    return None


def is_valid_schedule(schedule: str | None) -> bool:
    """Return True iff ``schedule`` parses as a documented schedule string.

    Accepted forms (mirroring the rest of this module):
      - ``"every Nm"`` / ``"every Nh"`` with N a non-negative integer
        (``every 0m`` = always due, useful for force-resync of a row whose
        previous attempt errored without recording last_sync — bypasses
        the rate limit on the next ``/api/sync/trigger`` tick)
      - ``"daily HH:MM"`` (24-h, UTC) optionally comma-separated:
        ``"daily 07:00,13:00"``
      - ``"cron <5-field expr>"`` (UTC): standard minute/hour/day-of-month/
        month/day-of-week cron with ``*``, comma lists, ranges, and steps.
        Each field is validated against its range (minute 0-59, hour 0-23,
        day-of-month 1-31, month 1-12, day-of-week 0-6).
      - ``"on_change"`` — checked on every sync cycle; extracted only when
        the upstream source reports a change.
      - ``"manual"`` — never picked up by the cadence sweep.

    Anything else — including ``None``, empty string, or a parseable-looking
    but out-of-range value (``"daily 25:00"`` or ``"cron 99 5 7 * *"``) —
    returns False. Pydantic validators on the admin API call this to reject
    malformed input with 422 instead of accepting it and silently
    no-op'ing later.
    """
    if not schedule or not isinstance(schedule, str):
        return False
    if schedule.strip().lower() in ("on_change", "manual"):
        return True
    interval = parse_interval_minutes(schedule)
    if interval is not None:
        return interval >= 0
    match = DAILY_PATTERN.match(schedule)
    if match:
        return bool(_parse_daily_times(match.group(1)))
    cron_match = CRON_PATTERN.match(schedule)
    if cron_match:
        return _parse_cron_fields(cron_match.group(1)) is not None
    return False


def shortest_gap_minutes(schedule: str | None) -> int | None:
    if schedule is None or not is_valid_schedule(schedule):
        return None
    interval = parse_interval_minutes(schedule)
    if interval is not None:
        return interval
    daily = DAILY_PATTERN.match(schedule)
    if daily:
        times = _parse_daily_times(daily.group(1))
    else:
        cron = CRON_PATTERN.match(schedule)
        fields = _parse_cron_fields(cron.group(1)) if cron else None
        if fields is None:
            return None
        times = _cron_day_times(fields)
    minutes = sorted({hour * 60 + minute for hour, minute in times})
    if not minutes:
        return None
    gaps = [later - earlier for earlier, later in pairwise(minutes)]
    if daily or _cron_runs_on_consecutive_days(fields):
        gaps.append(minutes[0] + 24 * 60 - minutes[-1])
    return min(gaps) if gaps else None


def _cron_runs_on_consecutive_days(fields: list[set[int]]) -> bool:
    for year in range(2000, 2400):
        for month in sorted(fields[3]):
            for day_of_month in sorted(fields[2]):
                try:
                    day = date(year, month, day_of_month)
                except ValueError:
                    continue
                if _cron_date_matches(day, fields) and _cron_date_matches(day + timedelta(days=1), fields):
                    return True
    return False


def next_due_at(
    schedule: str | None,
    last_sync_iso: str | None,
    now: datetime | None = None,
    *,
    report_missed: bool = False,
    tz: str | None = None,
) -> datetime | None:
    """Best-effort "when will this next fire" — DISPLAY ONLY (TCRD-226's
    source-card "last/next scheduled run" line). Never the source of truth
    for an actual dispatch decision — that stays :func:`is_table_due`,
    called fresh at dispatch time; this only estimates a hint for a human.

    Supports the two forms with a well-defined single next occurrence:

    - ``"every Nm"`` / ``"every Nh"`` — ``last_sync + N`` (or ``now`` when
      never run, since :func:`is_table_due` already treats "never run" as
      due immediately).
    - ``"daily HH:MM[,HH:MM,...]"`` — the earliest listed time strictly
      after ``now``, rolling to tomorrow when every listed time today has
      already passed.

    A daily or cron slot the dispatcher would take on its next sweep (never
    run, or missed since the last run) is ``now``.

    - ``"cron <5-field expr>"`` — the first occurrence strictly after ``now``
      (:func:`_next_cron_occurrence`), walked from the same field sets
      :func:`is_table_due` matches against, so an estimate can never name a
      day the dispatcher would not fire on.

    Returns ``None`` for ``None``/empty/invalid input, and for a cron
    expression whose body does not parse.
    """
    if now is None:
        now = datetime.now(UTC)
    if not is_valid_schedule(schedule):
        return None
    assert schedule is not None  # is_valid_schedule(None) is False, so unreachable below
    try:
        zone = resolve_zone(tz)
    except ValueError:
        return None

    interval_minutes = parse_interval_minutes(schedule)
    if interval_minutes is not None:
        if not last_sync_iso:
            return now
        last_sync = _parse_timestamp(last_sync_iso)
        if last_sync is None:
            return now
        if last_sync.tzinfo is None:
            last_sync = last_sync.replace(tzinfo=UTC)
        return last_sync + timedelta(minutes=interval_minutes)

    # A slot the dispatcher would take on its next sweep — never run, or one
    # missed since the last run (`is_table_due` catches those up) — is due
    # NOW. Estimating the next FUTURE slot instead told a reader "in 20h"
    # about a run that fires within the minute.
    def _pending() -> bool:
        return not last_sync_iso or is_table_due(schedule, last_sync_iso, now=now, tz=tz)

    def _last_run() -> datetime | None:
        if not (report_missed and last_sync_iso):
            return None
        parsed = _parse_timestamp(last_sync_iso)
        if parsed is None:
            return None
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    match = DAILY_PATTERN.match(schedule)
    if match:
        target_times = _parse_daily_times(match.group(1))
        last_run = _last_run()
        next_daily = (
            _next_daily_occurrence
            if zone is None
            else (lambda after, times: _next_daily_occurrence_zoned(after, times, zone))
        )
        missed = next_daily(last_run, target_times) if last_run else None
        if missed is not None and missed <= now:
            return missed
        if _pending():
            return now
        return next_daily(now, target_times)

    cron_match = CRON_PATTERN.match(schedule)
    if cron_match:
        fields = _parse_cron_fields(cron_match.group(1))
        if fields is None:
            return None
        last_run = _last_run()
        next_cron = (
            _next_cron_occurrence
            if zone is None
            else (lambda after, parsed: _next_cron_occurrence_zoned(after, parsed, zone))
        )
        missed = next_cron(last_run, fields) if last_run else None
        if missed is not None and missed <= now:
            return missed
        if _pending():
            return now
        return next_cron(now, fields)

    return None


def filter_due_tables(
    table_configs: list[dict],
    sync_state_repo,
    now: datetime | None = None,
) -> list[dict]:
    """Drop table configs whose ``sync_schedule`` says they are not due.

    Behaviour:
      - ``sync_schedule`` is None / empty / not a valid string → table passes
        through (no schedule = "sync on every tick", existing behaviour).
      - Valid schedule + last_sync within the cadence → drop.
      - Valid schedule + last_sync past cadence (or never) → keep.
      - Invalid schedule string → log a warning and let the table through
        (do NOT silently skip — operator surprise is worse than a redundant
        sync).

    ``sync_state_repo`` is duck-typed. It should expose
    ``get_table_state(table_id) -> row | None``; the whole ROW is needed, not
    just the timestamp, because the row's ``key_kind`` is what says whether
    it belongs to this table at all (#2606). A stand-in with only the older
    ``get_last_sync(table_id) -> datetime | None`` still works and is read
    the pre-#2606 way — the timestamps are the same, only the provenance
    check is unavailable. Either way a ``datetime`` may be naive and is then
    treated as UTC.
    """
    from src import disk_guard
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    if now is None:
        now = datetime.now(UTC)
    wait_gate = disk_guard.enabled() and getattr(sync_state_repo, "get_table_state", None) is not None
    out: list[dict] = []
    for tc in table_configs:
        # B1: sync_state.table_id is the registry `id` when a matching
        # registry row existed at write time (src.sync_state_key), so the
        # lookup resolves the canonical key first — `tc` IS the registry
        # row, so this is a plain field read via the shared resolver. A
        # sync_state row still keyed by `name` (legacy state the backfill
        # migration hasn't reached yet) is picked up by the name fallback
        # below — the same id-first/name-second resolution the other B1
        # readers use (`app/api/admin.py::list_registry`, `app/api/
        # sync.py::_build_manifest_for_user`). Keying name-first here (the
        # pre-B1 contract) would make an id != name table (auto-discovered
        # Keboola rows: id="in_c-crm_company", name="company") read
        # last_sync=None on every tick once writers re-key, degrading the
        # filter to "always sync" and defeating the schedule.
        name = tc.get("name") or tc.get("id")
        table_id = tc.get("id") or name
        fetched_state = (
            fetch_sync_state_row_for_registry_row(tc, sync_state_repo.get_table_state) if wait_gate else None
        )
        if wait_gate and disk_guard.wait_pending(fetched_state, now):
            logger.info("Table %s skipped: waiting for disk, retry not due yet", table_id)
            continue
        if wait_gate and disk_guard.is_waiting(fetched_state):
            out.append(tc)
            continue
        schedule = tc.get("sync_schedule")
        if not schedule:
            out.append(tc)
            continue
        if not is_valid_schedule(schedule):
            logger.warning(
                "Table %s has malformed sync_schedule %r — syncing anyway "
                "(fix the schedule string to suppress this message)",
                table_id,
                schedule,
            )
            out.append(tc)
            continue
        # #2606: resolve the ROW, then read its timestamp — never a bare
        # keyed read. This gate DECIDES WHETHER TO SYNC, so a foreign row
        # answering under this table's key does not merely display something
        # wrong: an orphan named after this table's id, freshly written with
        # `key_kind='name'`, would keep supplying a recent `last_sync` and
        # the live table would never be synced at all. The shared resolver
        # keeps the id-first/name-second lookup this always did (the legacy
        # fallback below, for a row written pre-B1 under the table's name)
        # and refuses only a hit the row's own provenance contradicts.
        _get_state = getattr(sync_state_repo, "get_table_state", None)
        if _get_state is not None:
            state = fetched_state if wait_gate else fetch_sync_state_row_for_registry_row(tc, _get_state)
            last_sync = (state or {}).get("last_sync")
        else:
            # Older duck-typed stand-in: timestamps only, no provenance.
            last_sync = sync_state_repo.get_last_sync(table_id)
            if last_sync is None and name and name != table_id:
                last_sync = sync_state_repo.get_last_sync(name)
        if last_sync is None:
            last_sync_iso = None
        else:
            if last_sync.tzinfo is None:
                last_sync = last_sync.replace(tzinfo=UTC)
            last_sync_iso = last_sync.isoformat()
        if is_table_due(schedule, last_sync_iso, now=now):
            out.append(tc)
        else:
            logger.info(
                "Table %s skipped: schedule=%r, last_sync=%s, not due yet",
                table_id,
                schedule,
                last_sync_iso,
            )
    return out


_DAY_NAMES = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)


def _and_join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _hhmm(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def describe_schedule(schedule: str | None, tz: str | None = None) -> str:
    """A cadence the way a person would say it — "Every hour", "Weekdays at
    06:00 UTC", "Mondays at 09:00 UTC" — for DISPLAY beside (never instead of)
    the stored expression, which stays the tooltip and the thing you edit.

    Covers the shapes a schedule is almost always written in; anything else,
    and anything that does not parse, comes back as the raw expression rather
    than a guess — a wrong plain-English sentence is worse than an honest
    cron line.
    """
    raw = (schedule or "").strip()
    if not raw or not is_valid_schedule(raw):
        return raw
    zone_label = (tz or "").strip() or "UTC"
    minutes = parse_interval_minutes(raw)
    if minutes is not None:
        if minutes <= 0:
            return raw
        if minutes % 60 == 0:
            hours = minutes // 60
            return "Every hour" if hours == 1 else f"Every {hours} hours"
        return "Every minute" if minutes == 1 else f"Every {minutes} minutes"
    daily = DAILY_PATTERN.match(raw)
    if daily:
        times = sorted({t.strip() for t in daily.group(1).split(",") if t.strip()})
        return f"Every day at {_and_join(times)} {zone_label}"
    cron = CRON_PATTERN.match(raw)
    if not cron:
        return raw
    parts = cron.group(1).split()
    if len(parts) != 5:
        return raw
    minute, hour, dom, month, dow = parts
    if not minute.isdigit():
        return raw
    if hour == "*" and dom == "*" and month == "*" and dow == "*":
        return f"Every hour at :{int(minute):02d}"
    if not hour.isdigit():
        return raw
    at = _hhmm(int(hour), int(minute))
    if month != "*":
        step = re.fullmatch(r"\*/(\d+)", month)
        # Only a step that divides the year: `*/5` fires in Jan, Jun and Nov,
        # then Jan again two months later, so "every 5 months" would be false.
        if step and dom.isdigit() and dow == "*" and int(step.group(1)) > 1 and 12 % int(step.group(1)) == 0:
            return f"Every {int(step.group(1))} months on the {_ordinal(int(dom))} at {at} {zone_label}"
        return raw
    if dom == "*":
        if dow == "*":
            return f"Every day at {at} {zone_label}"
        if dow == "1-5":
            return f"Weekdays at {at} {zone_label}"
        if dow in ("0,6", "6,0"):
            return f"Weekends at {at} {zone_label}"
        days = dow.split(",")
        if all(d.isdigit() and 0 <= int(d) <= 6 for d in days):
            names = [_DAY_NAMES[int(d)] + "s" for d in sorted(set(days), key=lambda d: (int(d) + 6) % 7)]
            return f"{_and_join(names)} at {at} {zone_label}"
        return raw
    if dom.isdigit() and dow == "*":
        return f"Monthly on the {_ordinal(int(dom))} at {at} {zone_label}"
    return raw
