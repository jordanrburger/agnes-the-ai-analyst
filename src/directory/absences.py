from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.repositories import RequiresPostgresBackend, directory_absences_repo
from src.user_identity import normalize_email

JOIN_LOOKBACK_DAYS = 30
UPCOMING_DAYS = 14
RANGE_DAYS_MAX = 366
ABSENCES_SHOWN_MAX = 50
UNMATCHED_SHOWN = 100
APPROVED = "approved"


@dataclass(frozen=True)
class Period:
    start_date: date
    end_date: date
    start_half_day: bool = False
    end_half_day: bool = False


def today() -> date:
    return datetime.now(UTC).date()


def _approved(status: str | None) -> bool:
    return status is None or status.strip().lower() == APPROVED


def import_absences(
    source: str,
    rows: list[dict[str, Any]],
    *,
    dry_run: bool,
    from_date: date | None = None,
    to_date: date | None = None,
) -> dict[str, Any]:
    kept: list[dict[str, Any]] = []
    not_approved = 0
    outside = 0
    unreadable: set[str] = set()
    for row in rows:
        if not _approved(row.get("status")):
            not_approved += 1
            continue
        if (from_date and row["end_date"] < from_date) or (to_date and row["start_date"] > to_date):
            outside += 1
            continue
        email = normalize_email(row["email"])
        if "@" not in email:
            unreadable.add(email)
            continue
        kept.append(
            {
                "email": email,
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "start_half_day": bool(row.get("start_half_day")),
                "end_half_day": bool(row.get("end_half_day")),
            }
        )
    written = directory_absences_repo().replace(source, kept, from_date=from_date, to_date=to_date, dry_run=dry_run)
    unmatched = sorted(unreadable | set(written["unmatched"]))
    return {
        "source": source,
        "dry_run": dry_run,
        "from_date": from_date,
        "to_date": to_date,
        "received": len(rows),
        "stored": written["stored"],
        "outside_range": outside,
        "not_approved": not_approved,
        "unmatched": len(unmatched),
        "unmatched_emails": unmatched[:UNMATCHED_SHOWN],
        "removed": written["removed"],
    }


def _adjoins(last: Period, nxt: Period) -> bool:
    if nxt.start_date <= last.end_date:
        return True
    return nxt.start_date == last.end_date + timedelta(days=1) and not last.end_half_day and not nxt.start_half_day


def merged(periods: Iterable[Period]) -> list[Period]:
    out: list[Period] = []
    for period in sorted(periods, key=lambda p: (p.start_date, p.start_half_day, p.end_date)):
        last = out[-1] if out else None
        if last is None or not _adjoins(last, period):
            out.append(period)
            continue
        if period.end_date > last.end_date:
            end, end_half = period.end_date, period.end_half_day
        elif period.end_date == last.end_date:
            end, end_half = last.end_date, last.end_half_day and period.end_half_day
        else:
            end, end_half = last.end_date, last.end_half_day
        start_half = last.start_half_day and not (period.start_date == last.start_date and not period.start_half_day)
        out[-1] = Period(last.start_date, end, start_half, end_half)
    return out


def _shown(period: Period, *, now: bool) -> dict[str, Any]:
    return {
        "start_date": period.start_date,
        "end_date": period.end_date,
        "start_half_day": period.start_half_day,
        "end_half_day": period.end_half_day,
        "today": now,
    }


def away_view(periods: Iterable[Period], on: date) -> dict[str, Any] | None:
    joined = merged(periods)
    for period in joined:
        if period.start_date <= on <= period.end_date:
            return _shown(period, now=True)
    horizon = on + timedelta(days=UPCOMING_DAYS)
    upcoming = [p for p in joined if on < p.start_date <= horizon]
    return _shown(upcoming[0], now=False) if upcoming else None


def _shifted(day: date, days: int) -> date:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.max if days > 0 else date.min


def _stretches(wanted: list[str] | None, first: date, last: date | None) -> dict[str, list[Period]]:
    lo = _shifted(first, -JOIN_LOOKBACK_DAYS)
    hi = None if last is None else _shifted(last, JOIN_LOOKBACK_DAYS)
    repo = directory_absences_repo()
    joined: dict[str, list[Period]] = {}
    emails = wanted
    while True:
        found = repo.periods(lo, emails, until=hi)
        earliest: date | None = None
        latest: date | None = None
        again: set[str] = set()
        for email, rows in found.items():
            joined[email] = merged(Period(*row) for row in rows)
            for period in joined[email]:
                if period.end_date < first or (last is not None and period.start_date > last):
                    continue
                if period.start_date <= lo:
                    earliest = min(earliest or period.start_date, period.start_date)
                    again.add(email)
                if hi is not None and period.end_date >= hi:
                    latest = max(latest or period.end_date, period.end_date)
                    again.add(email)
        wider_lo = lo if earliest is None else _shifted(earliest, -JOIN_LOOKBACK_DAYS)
        wider_hi = hi if latest is None else _shifted(latest, JOIN_LOOKBACK_DAYS)
        if not again or (wider_lo, wider_hi) == (lo, hi):
            return joined
        lo, hi = wider_lo, wider_hi
        emails = sorted(again)


def away_by_email(emails: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    on = today()
    wanted = None if emails is None else sorted({normalize_email(e) for e in emails if e})
    if wanted == []:
        return {}
    try:
        found = _stretches(wanted, on, None)
    except RequiresPostgresBackend:
        return {}
    shown: dict[str, dict[str, Any]] = {}
    for email, periods in found.items():
        view = away_view(periods, on)
        if view is not None:
            shown[email] = view
    return shown


def away_today(emails: Iterable[str] | None = None) -> set[str]:
    return {email for email, view in away_by_email(emails).items() if view["today"]}


def absences_between(emails: Iterable[str], start: date, end: date) -> dict[str, list[dict[str, Any]]]:
    wanted = sorted({normalize_email(e) for e in emails if e})
    if not wanted:
        return {}
    try:
        found = _stretches(wanted, start, end)
    except RequiresPostgresBackend:
        return {}
    shown: dict[str, list[dict[str, Any]]] = {}
    for email, periods in found.items():
        overlapping = [
            {
                "start_date": p.start_date,
                "end_date": p.end_date,
                "start_half_day": p.start_half_day,
                "end_half_day": p.end_half_day,
            }
            for p in periods
            if p.start_date <= end and p.end_date >= start
        ]
        if overlapping:
            shown[email] = overlapping
    return shown
