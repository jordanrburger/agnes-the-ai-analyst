from __future__ import annotations

from datetime import date, datetime

from src.repositories import usage_days_repo, usage_repo, use_pg


def _ready(*families: str) -> bool:
    if not use_pg():
        return False
    repo = usage_days_repo()
    return all(repo.ready(family) for family in families)


def kpis(since: datetime) -> dict:
    if _ready("sessions", "events"):
        return usage_days_repo().adoption_kpis(since)
    return usage_repo().adoption_kpis(since)


def top_users(since: datetime, limit: int = 10) -> list[dict]:
    if _ready("sessions"):
        return usage_days_repo().adoption_top_users(since, limit=limit)
    return usage_repo().adoption_top_users(since, limit=limit)


def sessions_series(start_date: date) -> dict[date, dict]:
    if _ready("sessions"):
        return usage_days_repo().adoption_sessions_series(start_date)
    return usage_repo().adoption_sessions_series(start_date)


def events_series(start_date: date) -> dict[date, dict]:
    if _ready("events"):
        return usage_days_repo().adoption_events_series(start_date)
    return usage_repo().adoption_events_series(start_date)


def session_days(since: datetime, until: date) -> list[dict]:
    if _ready("sessions"):
        return usage_days_repo().adoption_session_days(since, until)
    return usage_repo().adoption_session_days(since, until)


def activity_by_day(since: datetime) -> list[dict]:
    if _ready("activity"):
        return usage_days_repo().activity_by_day(since)
    return usage_repo().summary_activity_by_day(None, since)


def day_token_sums(since: datetime, until: date) -> list[tuple] | None:
    if not _ready("activity"):
        return None
    return usage_days_repo().token_sums(since, until, None, True)
