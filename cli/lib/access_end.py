from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import typer

ENDS_HELP = (
    "Last day of access, YYYY-MM-DD (access runs through that day, ending at 00:00 the next day in --tz) "
    "or a full ISO 8601 time. Applies to the people or groups named in this command. Needs --user or --group."
)
NO_END_HELP = "Remove the end date from the people or groups named in this command."
TZ_HELP = "IANA time zone for a date-only --ends, e.g. Europe/Prague (default: this computer's zone)."


def _fail(message: str) -> None:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(2)


def resolve_end(value: str, tz: str | None) -> datetime:
    text = value.strip()
    zone = None
    if tz:
        try:
            zone = ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            _fail(f"--tz {tz!r} is not a known time zone (use a name like Europe/Prague)")
    try:
        day = date.fromisoformat(text) if len(text) == 10 else None
    except ValueError:
        day = None
    if day is not None:
        naive = datetime.combine(day + timedelta(days=1), time.min)
        return naive.replace(tzinfo=zone) if zone else naive.astimezone()
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        _fail(f"--ends {value!r} is neither YYYY-MM-DD nor an ISO 8601 time")
    if moment.tzinfo is None:
        return moment.replace(tzinfo=zone) if zone else moment.astimezone()
    return moment


def describe(moment: datetime) -> str:
    return f"{moment.strftime('%Y-%m-%d %H:%M')} {moment.tzname() or moment.strftime('%z')}"


def end_value(
    ends: str | None, no_end: bool, tz: str | None, *, target_given: bool = True, tz_alone_ok: bool = False
) -> tuple[bool, str | None]:
    if ends is not None and no_end:
        _fail("--ends and --no-end cannot be combined")
    if tz and ends is None and not tz_alone_ok:
        _fail("--tz needs --ends")
    if ends is None and not no_end:
        return False, None
    if not target_given:
        _fail("--ends and --no-end need --user or --group to apply to")
    if no_end:
        return True, None
    moment = resolve_end(ends, tz)
    typer.echo(f"Access ends {describe(moment)}", err=True)
    return True, moment.isoformat()


def stamp_label(ends_at: str | None, ended: bool | None = None) -> str:
    if not ends_at:
        return ""
    try:
        moment = datetime.fromisoformat(str(ends_at)).astimezone()
    except ValueError:
        return f"ends {ends_at}"
    return f"{'ended on' if ended else 'ends'} {describe(moment)}"
