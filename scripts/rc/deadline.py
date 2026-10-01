#!/usr/bin/env python3
"""How many minutes the night's tests may run so the semaphore still goes out by the deadline.

A night is named by the date of its morning (the clock rule: the Prague date of now + 3 h), so
the deadline of night 2026-10-02 at 05:30 is 2026-10-02 05:30 Prague time. The budget is the
time left until the deadline minus what the jobs after the tests need, capped at the suite's
own timeout. Below a minimum the tests are not started at all, and the semaphore says so.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

EXIT_OK = 0
EXIT_USAGE = 2


class DeadlineError(Exception):
    pass


@dataclass(frozen=True)
class Budget:
    minutes: int
    run: bool
    deadline: datetime
    reason: str


def parse_clock(text: str) -> time:
    try:
        hours, minutes = text.split(":")
        return time(int(hours), int(minutes))
    except ValueError as exc:
        raise DeadlineError(f"{text!r} is not a HH:MM time") from exc


def parse_night(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise DeadlineError(f"night {text!r} is not a YYYY-MM-DD date") from exc


def deadline_of(night: date, clock: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(night, clock, tzinfo=tz)


def budget(
    now: datetime,
    *,
    night: date,
    clock: time,
    tz: ZoneInfo,
    cap_minutes: int,
    reserve_minutes: int,
    min_minutes: int,
    max_lead_hours: int,
) -> Budget:
    if now.tzinfo is None:
        raise DeadlineError("now must be timezone-aware")
    for name, value in (("cap", cap_minutes), ("min", min_minutes)):
        if value <= 0:
            raise DeadlineError(f"{name} minutes must be positive, got {value}")
    if reserve_minutes < 0:
        raise DeadlineError(f"reserve minutes must not be negative, got {reserve_minutes}")
    deadline = deadline_of(night, clock, tz)
    lead = deadline.astimezone(UTC) - now.astimezone(UTC)
    if lead > timedelta(hours=max_lead_hours):
        raise DeadlineError(
            f"the deadline of night {night} ({deadline.isoformat()}) is more than {max_lead_hours} h away; "
            "is the night right?"
        )
    left = math.floor((lead - timedelta(minutes=reserve_minutes)).total_seconds() / 60)
    minutes = min(cap_minutes, left)
    if minutes < min_minutes:
        return Budget(
            minutes=min_minutes,
            run=False,
            deadline=deadline,
            reason=(
                f"only {max(left, 0)} minutes left before the {clock.strftime('%H:%M')} deadline "
                f"after {reserve_minutes} kept for the semaphore; the tests need at least {min_minutes}"
            ),
        )
    capped = "the suite's timeout" if minutes == cap_minutes else f"the {clock.strftime('%H:%M')} deadline"
    return Budget(minutes=minutes, run=True, deadline=deadline, reason=f"{minutes} minutes, set by {capped}")


def _write_output(path: str | None, values: dict[str, str]) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in values.items())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Print and write to $GITHUB_OUTPUT `minutes` (a step timeout), `run` (true|false), `deadline` "
            "(ISO) and `reason` for the tests of one night. Exit 2 on a malformed input or a night whose "
            "deadline is implausibly far away."
        )
    )
    parser.add_argument("--night", required=True, help="the night, YYYY-MM-DD (the date of its morning)")
    parser.add_argument("--deadline", required=True, help="HH:MM local time the semaphore must be out by")
    parser.add_argument("--tz", required=True, help="the IANA time zone of the deadline, e.g. Europe/Prague")
    parser.add_argument("--cap-minutes", required=True, type=int, help="the suite's own timeout")
    parser.add_argument("--reserve-minutes", required=True, type=int, help="minutes kept for the jobs after")
    parser.add_argument("--min-minutes", required=True, type=int, help="below this the tests do not start")
    parser.add_argument(
        "--max-lead-hours", required=True, type=int, help="a deadline further away than this is an input error"
    )
    parser.add_argument("--now", help="ISO-8601 instant to compute from (tests); default: the current time")
    args = parser.parse_args(argv)
    try:
        tz = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError):
        print(f"deadline: unknown time zone {args.tz!r}", file=sys.stderr)
        return EXIT_USAGE
    try:
        now = datetime.fromisoformat(args.now) if args.now else datetime.now(UTC)
        result = budget(
            now,
            night=parse_night(args.night),
            clock=parse_clock(args.deadline),
            tz=tz,
            cap_minutes=args.cap_minutes,
            reserve_minutes=args.reserve_minutes,
            min_minutes=args.min_minutes,
            max_lead_hours=args.max_lead_hours,
        )
    except (DeadlineError, ValueError) as exc:
        print(f"deadline: {exc}", file=sys.stderr)
        return EXIT_USAGE
    values = {
        "minutes": str(result.minutes),
        "run": "true" if result.run else "false",
        "deadline": result.deadline.isoformat(),
        "reason": result.reason,
    }
    _write_output(os.environ.get("GITHUB_OUTPUT"), values)
    print(f"deadline {values['deadline']}: run={values['run']}, {result.reason}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
