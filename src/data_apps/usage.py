from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_DAYS = 30
MAX_DAYS = 365
MAX_VIEWERS_LISTED = 100

_DOCUMENT_DESTINATIONS = frozenset({"document", "iframe"})
_ID_SEGMENT = re.compile(
    r"^(?:\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,})$", re.IGNORECASE
)
_SAFE_SEGMENT = re.compile(r"^[a-z0-9._~-]+$")
MAX_PATH_LENGTH = 200
MAX_PATH_SEGMENTS = 1


def path_usage_enabled() -> bool:
    return counts_every_open()


def _normalize_segment(segment: str) -> str:
    if _ID_SEGMENT.fullmatch(segment):
        return ":id"
    segment = segment.lower()
    return segment if _SAFE_SEGMENT.fullmatch(segment) else ":other"


def normalize_path(path: str) -> str:
    path = path.split("?", 1)[0].split("#", 1)[0]
    segments = [s for s in path.split("/") if s][:MAX_PATH_SEGMENTS]
    return ("/" + "/".join(_normalize_segment(s) for s in segments))[:MAX_PATH_LENGTH]


def tracking_enabled(row: Mapping[str, Any]) -> bool:
    return bool(row.get("usage_tracking"))


def counts_every_open() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return use_pg() and bool(switch_value("open_counts"))


def is_document_navigation(method: str, headers: Mapping[str, str]) -> bool:
    if method.upper() != "GET":
        return False
    destination = (headers.get("sec-fetch-dest") or "").lower()
    if destination:
        return destination in _DOCUMENT_DESTINATIONS
    if headers.get("x-requested-with"):
        return False
    return "text/html" in (headers.get("accept") or "").lower()


def record_open(row: Mapping[str, Any], user_id: str, named: bool = True) -> None:
    try:
        from src.repositories import data_app_usage_repo

        data_app_usage_repo().record_open(row["id"], user_id, named=named)
    except Exception:
        log.exception("data app usage recording failed for app=%s", row.get("slug"))


def record_path_open(row: Mapping[str, Any], user_id: str, path: str, named: bool = True) -> None:
    try:
        from src.repositories import data_app_usage_repo

        data_app_usage_repo().record_path_open(row["id"], user_id, normalize_path(path), named=named)
    except Exception:
        log.exception("data app path usage recording failed for app=%s", row.get("slug"))


def _path_rows(rows: list[dict[str, Any]], app_viewers: int) -> list[dict[str, Any]]:
    return [{**row, "share": round(row["unique_viewers"] / app_viewers, 4) if app_viewers else 0.0} for row in rows]


def _named_viewers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.repositories import users_repo

    users = users_repo()
    named = []
    for row in rows:
        user = users.get_by_id(row["user_id"]) or {}
        named.append(
            {
                "user_id": row["user_id"],
                "name": user.get("name") or user.get("email") or row["user_id"],
                "email": user.get("email"),
                "opens": row["opens"],
                "last_opened_at": row["last_opened_at"],
            }
        )
    return named


def _filled_series(daily: list[dict[str, Any]], since: date, today: date) -> list[dict[str, Any]]:
    by_day = {entry["day"]: entry for entry in daily}
    series = []
    day = since
    while day <= today:
        entry = by_day.get(day)
        series.append(
            {
                "day": day.isoformat(),
                "opens": entry["opens"] if entry else 0,
                "unique_viewers": entry["unique_viewers"] if entry else 0,
            }
        )
        day += timedelta(days=1)
    return series


def build_report(row: Mapping[str, Any], days: int) -> dict[str, Any]:
    from src.repositories import data_app_usage_repo

    repo = data_app_usage_repo()
    today = datetime.now(UTC).date()
    since = today - timedelta(days=days - 1)
    every_open = counts_every_open()
    summary = repo.summary(row["id"], since=since, every_open=every_open)
    report = {
        "slug": row["slug"],
        "usage_tracking": tracking_enabled(row),
        "days": days,
        "summary": summary,
        "daily": _filled_series(repo.daily(row["id"], since=since, every_open=every_open), since, today),
        "viewers": _named_viewers(repo.viewers(row["id"], since=since, limit=MAX_VIEWERS_LISTED)),
    }
    if path_usage_enabled():
        report["paths"] = _path_rows(
            repo.paths(row["id"], since=since, every_open=every_open), summary["unique_viewers"]
        )
    return report


def attach_totals(apps: list[dict[str, Any]], user_id: str, is_admin: bool) -> None:
    every_open = counts_every_open()
    if every_open:
        visible = [app for app in apps if app.get("kind") != "linked"]
    else:
        visible = [
            app for app in apps if app.get("usage_tracking") and (is_admin or app.get("owner_user_id") == user_id)
        ]
    if not visible:
        return
    from src.repositories import data_app_usage_repo

    totals = data_app_usage_repo().totals([app["id"] for app in visible], every_open=every_open)
    for app in visible:
        found = totals.get(app["id"], {})
        app["opens_total"] = found.get("opens", 0)
        app["opens_unique"] = found.get("unique", 0)
