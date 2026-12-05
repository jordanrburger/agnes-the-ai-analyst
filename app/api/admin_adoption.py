"""Adoption dashboard endpoints — `/api/admin/adoption/*`.

A business-facing view of how the system is actually used (active users,
time spent, skills, sessions), distinct from the technical telemetry /
sessions / activity pages. All data is aggregated on the fly from
``usage_session_summary`` (time / sessions / tokens / prompts) and
``usage_events`` (distinct-users-per-day, skill events); no new tables.

KPI cards reflect a selectable window (24h / 7d / 30d); the trend series
always covers the last 30 days at daily granularity. A per-user
drill-down mirrors the same shape scoped to one user.

All admin-only, audit-logged (suppressed via the shared cache so a busy
dashboard doesn't flood audit_log).
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.activity import _should_audit
from app.auth.access import require_admin
from app.services import adoption_reads, usage_stats
from app.switches import switch_value
from src import connector_activity
from src.product_events import emit
from src.audit_helpers import log_safe
from src.repositories import (
    audit_repo,
    product_events_repo,
    usage_repo,
    use_pg,
    users_repo,
)
from src.session_telemetry.upload_only import upload_only

router = APIRouter(prefix="/api/admin/adoption", tags=["admin-adoption"])
logger = logging.getLogger(__name__)

_WINDOW_DAYS = {"24h": 1, "7d": 7, "30d": 30}
_TREND_DAYS = 30

AdoptionWindow = Literal["24h", "7d", "30d"]


class AdoptionKpisResponse(BaseModel):
    window: AdoptionWindow
    cost_usd: float | None
    active_users: int
    active_seconds: int
    wall_seconds: int
    active_hours: float
    wall_hours: float
    sessions: int
    prompts: int
    skill_invocations: int
    distinct_skills: int
    tokens: int
    tool_calls: int
    tool_errors: int
    connector_calls: int
    connector_users: int


class AdoptionDay(BaseModel):
    day: str
    active_hours: float
    wall_hours: float
    sessions: int
    prompts: int
    tokens: int
    skill_invocations: int
    active_users: int
    connector_calls: int


class AdoptionSeriesResponse(BaseModel):
    start_date: str
    days: list[AdoptionDay]


class AdoptionTopUserRow(BaseModel):
    user_id: str | None
    username: str | None
    name: str | None
    email: str | None
    registered: bool
    active_seconds: int
    active_hours: float
    sessions: int
    prompts: int
    tokens: int
    connector_calls: int
    last_active: str | None
    cost_usd: float | None
    upload_only: bool | None = None


class AdoptionTopUsersResponse(BaseModel):
    window: AdoptionWindow
    rows: list[AdoptionTopUserRow]


class AdoptionUsageRow(BaseModel):
    user_id: str | None
    username: str | None
    name: str | None
    email: str | None
    day: str | None = None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    tokens: int
    prompts: int
    sessions: int
    cost_usd: float | None


class AdoptionUsageResponse(BaseModel):
    since: str
    until: str
    by: Literal["person", "day"]
    next_cursor: str | None
    rows: list[AdoptionUsageRow]


class AdoptionTopSkillRow(BaseModel):
    skill_name: str
    invocations: int
    distinct_users: int


class AdoptionTopSkillsResponse(BaseModel):
    window: AdoptionWindow
    rows: list[AdoptionTopSkillRow]


class AdoptionModelCount(BaseModel):
    model: str
    count: int


class AdoptionUserKpisResponse(BaseModel):
    window: AdoptionWindow
    user_id: str
    username: str
    email: str | None
    active_seconds: int
    wall_seconds: int
    active_hours: float
    wall_hours: float
    sessions: int
    prompts: int
    tokens: int
    tool_calls: int
    tool_errors: int
    connector_calls: int
    last_active: str | None
    distinct_tools: int
    distinct_skills: int
    active_days: int
    models: list[AdoptionModelCount]
    cost_usd: float | None
    cost_unpriced_sessions: int
    cost_unpriced_tokens: int
    upload_only: bool | None = None


class AdoptionUserDay(BaseModel):
    day: str
    active_hours: float
    wall_hours: float
    sessions: int
    prompts: int
    tokens: int
    skill_invocations: int
    tool_calls: int
    connector_calls: int


class AdoptionUserSeriesResponse(BaseModel):
    start_date: str
    days: list[AdoptionUserDay]


class AdoptionUserSkillRow(BaseModel):
    skill_name: str
    invocations: int


class AdoptionUserTopSkillsResponse(BaseModel):
    window: AdoptionWindow
    rows: list[AdoptionUserSkillRow]


class AdoptionUserToolRow(BaseModel):
    tool_name: str
    invocations: int


class AdoptionUserTopToolsResponse(BaseModel):
    window: AdoptionWindow
    rows: list[AdoptionUserToolRow]


def _cutoff(window: str) -> datetime:
    return usage_stats.period_start(_WINDOW_DAYS.get(window) or _WINDOW_DAYS["7d"])


def _norm_window(window: str) -> str:
    return window if window in _WINDOW_DAYS else "7d"


def _usage(user_ids: list[str] | None, since: datetime) -> dict[str, dict] | None:
    try:
        return usage_stats.usage_totals_by_user(user_ids, since)
    except Exception:
        logger.exception("token and cost read failed; adoption falls back to session-start tokens, no cost")
        return None


def _turn_days(user_id: str | None, start: date) -> dict[date, dict] | None:
    try:
        since = datetime.combine(start, datetime.min.time(), UTC)
        days = (
            adoption_reads.activity_by_day(since)
            if user_id is None
            else usage_repo().summary_activity_by_day(user_id, since)
        )
    except Exception:
        logger.exception("turn read failed; the adoption trend falls back to session-start prompts and tokens")
        return None
    return {date.fromisoformat(row["day"]): row for row in days}


def _connector_calls(since: datetime) -> list[dict]:
    groups = audit_repo().mcp_tool_call_groups(since)
    return connector_activity.connector_calls(groups)


def _connector_by_user(calls: list[dict]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in calls:
        totals[row["user_id"]] = totals.get(row["user_id"], 0) + row["calls"]
    return totals


def _connector_by_day(calls: list[dict], user_id: str | None = None) -> dict[date, int]:
    totals: dict[date, int] = {}
    for row in calls:
        if user_id is None or row["user_id"] == user_id:
            totals[row["day"]] = totals.get(row["day"], 0) + row["calls"]
    return totals


_ALL_ROWS = 2**62


def _fold_username_only(rows: list[dict]) -> tuple[list[dict], dict[str, tuple[int, int]]]:
    people = {r["user_id"]: r for r in rows if r.get("user_id")}
    out = list(people.values())
    legacy: dict[str, tuple[int, int]] = {}
    for r in rows:
        if r.get("user_id"):
            continue
        owner_id = r["user_id"] = r.get("resolved_user_id")
        if not owner_id:
            out.append(r)
            continue
        tokens, prompts = legacy.get(owner_id, (0, 0))
        legacy[owner_id] = (tokens + r["tokens"], prompts + r["prompts"])
        owner = people.get(owner_id)
        if owner is None:
            people[owner_id] = r
            out.append(r)
            continue
        for key in ("active_seconds", "sessions", "prompts", "tokens"):
            owner[key] += r[key]
        owner["last_active"] = max(filter(None, (owner["last_active"], r["last_active"])), default=None)
    return out, legacy


def _attribute_connector_calls(rows: list[dict], by_user: dict[str, int]) -> set[str]:
    consumed: set[str] = set()
    for r in sorted(rows, key=lambda row: row.get("user_id") is None):
        uid = r.get("user_id") or r.get("resolved_user_id")
        calls = by_user.get(uid, 0) if uid and uid not in consumed else 0
        r["connector_calls"] = calls
        if calls:
            consumed.add(uid)
    return consumed


def _connector_only_users(by_user: dict[str, int], consumed: set[str], last_seen: dict[str, datetime]) -> list[dict]:
    known = {u["id"]: u for u in users_repo().list_all() if u.get("id")}
    out = []
    for uid, calls in by_user.items():
        if uid in consumed:
            continue
        user = known.get(uid)
        out.append(
            {
                "user_id": uid,
                "username": _username_for_user(user) if user else None,
                "name": user.get("name") if user else None,
                "email": user.get("email") if user else None,
                "registered": user is not None,
                "calls": calls,
                "last_at": last_seen.get(uid),
            }
        )
    return out


def _connector_last_seen(calls: list[dict]) -> dict[str, datetime]:
    seen: dict[str, datetime] = {}
    for row in calls:
        at = row.get("last_at")
        if at is not None and (row["user_id"] not in seen or at > seen[row["user_id"]]):
            seen[row["user_id"]] = at
    return seen


def _hours(seconds: int) -> float:
    return round((seconds or 0) / 3600.0, 1)


def _username_for_user(user: dict) -> str:
    """Filesystem username for a users row — the email local-part.

    Same rule as ``admin_user_sessions._username_from_user`` and
    ``me._username_for_stats``; kept local so this module has no
    cross-import on an admin-only helper. If the mapping evolves, all
    copies must update together.
    """
    email: str = user.get("email", "") or ""
    return email.split("@")[0] if "@" in email else email


def _local_part(email: str) -> str:
    return email.split("@")[0] if email and "@" in email else (email or "")


def _enrich_with_users(rows: list[dict], users: list[dict] | None = None) -> list[dict]:
    """Attach the real ``users``-table identity (name / email / registered)
    to adoption rows so the UI renders the same person as ``/admin/users``.

    The adoption source (``usage_session_summary``) carries only a
    ``user_id`` (UUID == ``users.id``, present for sessions ingested after
    the v45 backfill) and ``username`` (the email local-part) — there is no
    full email column. Resolve by ``user_id`` first; for legacy rows without
    one, fall back to matching the local-part against ``users.email``, but
    only when it maps to exactly one user (a local-part owned by >1 user
    across domains is ambiguous and left unresolved). Unresolved rows get
    ``registered=False`` so the template shows a bare email + empty avatar.
    """
    users = users_repo().list_all() if users is None else users
    by_id: dict = {}
    by_local: dict = {}
    for u in users:
        uid = u.get("id")
        if uid:
            by_id[uid] = u
        lp = _local_part(u.get("email") or "")
        if lp:
            # None flags an ambiguous local-part (owned by >1 user) — once
            # ambiguous it stays unresolved, never silently picking one.
            by_local[lp] = None if lp in by_local else u
    for r in rows:
        user_id = r.get("user_id")
        match = by_id.get(user_id) if user_id else by_local.get(r.get("username") or "")
        r["resolved_user_id"] = match.get("id") if match else None
        r["name"] = match.get("name") if match else None
        r["email"] = match.get("email") if match else None
        r["registered"] = match is not None
    return rows


def _audit(user: dict, action: str, params: dict) -> None:
    actor_id = user.get("id") or "anonymous"
    if _should_audit(actor_id, {"endpoint": action, **params}):
        try:
            audit_repo().log(
                # client_kind intentionally omitted (F0 audit-context
                # autofill, Task 1) — this read isn't necessarily browser-only.
                user_id=actor_id,
                action=action,
                params=params,
                result="success",
            )
        except Exception:
            logger.exception("audit_log write failed for %s; continuing", action)


def _trend_start() -> date:
    """First day of the 30-day trend window (inclusive), so the response
    carries exactly _TREND_DAYS entries ending today (UTC)."""
    return datetime.now(UTC).date() - timedelta(days=_TREND_DAYS - 1)


def _turn_total(session_day: dict, turn_day: dict | None, key: str) -> int:
    if turn_day is None:
        return session_day.get(key, 0)
    return turn_day.get(key, 0) + session_day.get(f"unattributed_{key}", 0)


def _build_series(
    sessions_map: dict,
    events_map: dict,
    start: date,
    connector_map: dict[date, int],
    turn_days: dict[date, dict] | None,
    *,
    per_user: bool = False,
) -> list[dict]:
    """Zero-filled daily rows over the 30-day window. Missing days surface
    as zeros rather than gaps so the chart x-axis is continuous."""
    out = []
    for i in range(_TREND_DAYS):
        d = start + timedelta(days=i)
        s = sessions_map.get(d, {})
        e = events_map.get(d, {})
        t = None if turn_days is None else turn_days.get(d, {})
        row = {
            "day": d.isoformat(),
            "active_hours": _hours(s.get("active_seconds", 0)),
            "wall_hours": _hours(s.get("wall_seconds", 0)),
            "sessions": s.get("sessions", 0),
            "prompts": _turn_total(s, t, "prompts"),
            "tokens": _turn_total(s, t, "tokens"),
            "skill_invocations": e.get("skill_events", 0),
            "connector_calls": connector_map.get(d, 0),
        }
        if per_user:
            row["tool_calls"] = s.get("tool_calls", 0)
        else:
            row["active_users"] = e.get("active_users", 0)
        out.append(row)
    return out


# ===========================================================================
# Overall (system-wide) adoption
# ===========================================================================


@dataclass(frozen=True)
class _Active:
    kpis: dict
    connector_by_user: dict[str, int]
    session_rows: list[dict]
    people: int


def _active(cutoff: datetime) -> _Active:
    k = adoption_reads.kpis(cutoff)
    by_user = _connector_by_user(_connector_calls(cutoff))
    session_rows = _enrich_with_users(adoption_reads.top_users(cutoff, limit=_ALL_ROWS))
    consumed = _attribute_connector_calls(session_rows, by_user)
    connector_only = [uid for uid in by_user if uid not in consumed]
    return _Active(k, by_user, session_rows, k["active_users"] + len(connector_only))


def active_people(cutoff: datetime) -> int:
    return _active(cutoff).people


def _unattributed(session_rows: list[dict]) -> list[dict]:
    return [r for r in session_rows if not r.get("user_id")]


def unattributed_prompts(cutoff: datetime) -> int:
    return sum(r["prompts"] for r in _unattributed(adoption_reads.top_users(cutoff, limit=_ALL_ROWS)))


@router.get("/kpis", response_model=AdoptionKpisResponse)
def adoption_kpis(
    window: str = Query("7d"),
    user: dict = Depends(require_admin),
):
    """Headline adoption numbers for the selected window.

    ``cost_usd`` prices the window's tokens through the shared read model
    (``app.services.usage_stats``), so the figure here is the same one
    /me/activity shows its owner.
    """
    window = _norm_window(window)
    cutoff = _cutoff(window)
    active = _active(cutoff)
    k, by_user, session_rows = active.kpis, active.connector_by_user, active.session_rows
    usage = _usage(None, cutoff)
    unattributed = _unattributed(session_rows)
    unattributed_tokens = sum(r["tokens"] for r in unattributed)
    _audit(user, "adoption.kpis", {"window": window})
    return {
        "window": window,
        "cost_usd": None if usage is None else usage_stats.summed_cost(usage.values()),
        "active_users": active.people,
        "connector_calls": sum(by_user.values()),
        "connector_users": len(by_user),
        "active_seconds": k["active_seconds"],
        "wall_seconds": k["wall_seconds"],
        "active_hours": _hours(k["active_seconds"]),
        "wall_hours": _hours(k["wall_seconds"]),
        "sessions": k["sessions"],
        "prompts": k["prompts"]
        if usage is None
        else sum(u["prompts"] for u in usage.values()) + sum(r["prompts"] for r in unattributed),
        "skill_invocations": k["skill_invocations"],
        "distinct_skills": k["distinct_skills"],
        "tokens": k["tokens"] if usage is None else sum(u["total"] for u in usage.values()) + unattributed_tokens,
        "tool_calls": k["tool_calls"],
        "tool_errors": k["tool_errors"],
    }


@router.get("/series", response_model=AdoptionSeriesResponse)
def adoption_series(_user: dict = Depends(require_admin)):
    """Daily trend over the last 30 days (independent of the KPI window)."""
    start = _trend_start()
    days = _build_series(
        adoption_reads.sessions_series(start),
        adoption_reads.events_series(start),
        start,
        _connector_by_day(_connector_calls(datetime.combine(start, datetime.min.time(), UTC))),
        _turn_days(None, start),
    )
    return {"start_date": start.isoformat(), "days": days}


@router.get("/top-users", response_model=AdoptionTopUsersResponse)
def adoption_top_users(
    window: str = Query("7d"),
    q: str | None = None,
    limit: int = Query(10, ge=1, le=2000),
    _user: dict = Depends(require_admin),
):
    """Most active users in the window, ranked by active time.

    ``cost_usd`` prices each row's tokens through the SAME read model the KPI
    cards use, rather than a second pricing
    path that could disagree with the card above the table. It is `None` when
    the cost cannot be computed — which the UI must render as "unknown", never
    as zero. ``upload_only`` is true for a person who holds no telemetry token
    and none of whose sessions received telemetry in the window,
    whose numbers count only sessions uploaded from their Agnes workspace
    (``null`` while the telemetry off notice switch is off, and for a row with
    no account)."""
    window = _norm_window(window)
    cutoff = _cutoff(window)
    connector_rows = _connector_calls(cutoff)
    by_user = _connector_by_user(connector_rows)
    rows, legacy = _fold_username_only(_enrich_with_users(adoption_reads.top_users(cutoff, limit=_ALL_ROWS)))
    consumed = _attribute_connector_calls(rows, by_user)
    for extra in _connector_only_users(by_user, consumed, _connector_last_seen(connector_rows)):
        rows.append(
            {
                "user_id": extra["user_id"],
                "username": extra["username"],
                "name": extra["name"],
                "email": extra["email"],
                "registered": extra["registered"],
                "resolved_user_id": extra["user_id"] if extra["registered"] else None,
                "active_seconds": 0,
                "sessions": 0,
                "prompts": 0,
                "tokens": 0,
                "connector_calls": extra["calls"],
                "last_active": extra["last_at"].isoformat() if extra["last_at"] else None,
            }
        )
    needle = (q or "").lower()
    if needle:
        rows = [
            r
            for r in rows
            if any(needle in str(r.get(field) or "").lower() for field in ("username", "user_id", "email"))
        ]
    rows.sort(key=lambda r: (r["active_seconds"], r["connector_calls"]), reverse=True)
    rows = rows[:limit]
    usage = _usage([r["user_id"] for r in rows if r.get("user_id")], cutoff)
    marks = upload_only((r["resolved_user_id"] for r in rows if r.get("resolved_user_id")), cutoff)
    for r in rows:
        r["active_hours"] = _hours(r["active_seconds"])
        r["upload_only"] = None if marks is None else marks.get(r.get("resolved_user_id") or "")
        if usage is not None and r.get("user_id"):
            mine = usage[r["user_id"]]
            legacy_tokens, legacy_prompts = legacy.get(r["user_id"], (0, 0))
            r["tokens"] = mine["total"] + legacy_tokens
            r["prompts"] = mine["prompts"] + legacy_prompts
            r["cost_usd"] = None if r["user_id"] in legacy and not mine["total"] else usage_stats.summed_cost([mine])
        else:
            r["cost_usd"] = None
    return {"window": window, "rows": rows}


_USAGE_TOKENS = {
    "input": "input_tokens",
    "output": "output_tokens",
    "cache_read": "cache_read_tokens",
    "cache_creation": "cache_write_tokens",
}
_USAGE_COUNTS = (*_USAGE_TOKENS.values(), "tokens", "prompts", "sessions")


def _usage_report(start: datetime, until: date, by_day: bool) -> list[dict]:
    usage: dict[tuple, dict]
    if by_day:
        usage = usage_stats.usage_totals_by_user_day(start, until)
    else:
        usage = {(uid, None): totals for uid, totals in usage_stats.usage_totals_by_user(None, start, until).items()}
    return _usage_rows(usage, adoption_reads.session_days(start, until), by_day, users_repo().list_all())


def _usage_rows(usage: dict[tuple, dict], session_days: list[dict], by_day: bool, users: list[dict]) -> list[dict]:
    rows: dict[tuple, dict] = {}
    legacy: set[tuple] = set()

    def entry(user_id: str | None, username: str | None, day: str | None) -> tuple[tuple, dict]:
        key = (user_id or f"username:{username}", day if by_day else None)
        row = rows.setdefault(
            key,
            {"user_id": user_id, "username": username, "day": key[1], **dict.fromkeys(_USAGE_COUNTS, 0)},
        )
        return key, row

    for s in _enrich_with_users(session_days, users):
        key, row = entry(s["user_id"] or s["resolved_user_id"], s["username"], s["day"])
        row["username"] = row["username"] or s["username"]
        row["sessions"] += s["sessions"]
        if s["user_id"]:
            continue
        legacy.add(key)
        row["prompts"] += s["prompts"]
        for source, field in _USAGE_TOKENS.items():
            row[field] += s[source]
            row["tokens"] += s[source]
    for (user_id, day), totals in usage.items():
        _, row = entry(user_id, None, day)
        row["prompts"] += totals["prompts"]
        row["tokens"] += totals["total"]
        for source, field in _USAGE_TOKENS.items():
            row[field] += totals[source]
    out = []
    for key, row in rows.items():
        if not any(row[field] for field in ("tokens", "prompts", "sessions")):
            continue
        mine = usage.get(key)
        if key in legacy and not (mine and mine["total"]):
            row["cost_usd"] = None
        else:
            row["cost_usd"] = usage_stats.summed_cost([mine]) if mine else 0.0
        out.append(row)
    for row in _enrich_with_users(out, users):
        if row["username"] is None and row["email"]:
            row["username"] = _local_part(row["email"])
    out.sort(key=_usage_key)
    return out


def _usage_day_page(start: datetime, until: date, after_key: list[str] | None, limit: int) -> list[dict] | None:
    sums = adoption_reads.day_token_sums(start, until)
    if sums is None:
        return None
    sums_by_day: dict[str, list[tuple]] = {}
    for row in sums:
        sums_by_day.setdefault(row[1].isoformat(), []).append(row)
    first = start.date()
    if after_key is not None:
        try:
            first = max(first, date.fromisoformat(after_key[0]))
        except ValueError:
            pass
    users = users_repo().list_all()
    rows: list[dict] = []
    span = 1
    while first <= until and len(rows) <= limit:
        last = min(until, first + timedelta(days=span - 1))
        days = [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]
        usage = usage_stats.price_token_sums([row for day in days for row in sums_by_day.get(day, ())], by_day=True)
        chunk = _usage_rows(
            usage, adoption_reads.session_days(datetime.combine(first, time.min, UTC), last), True, users
        )
        rows += chunk if after_key is None else [row for row in chunk if _usage_key(row) > after_key]
        first = last + timedelta(days=1)
        span *= 2
    return rows


def _usage_key(row: dict) -> list[str]:
    return [row["day"] or "", row["user_id"] or f"username:{row['username']}"]


def _usage_cursor(by: str, key: list[str]) -> str:
    return base64.urlsafe_b64encode(json.dumps([by, *key]).encode()).decode()


def _usage_after(cursor: str, by: str) -> list[str]:
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except ValueError:
        key = None
    if not (isinstance(key, list) and len(key) == 3 and all(isinstance(part, str) for part in key) and key[0] == by):
        raise HTTPException(status_code=422, detail=f"after is not a cursor this endpoint returned for by={by}")
    return key[1:]


_USAGE_MAX_DAYS = 92
_USAGE_PAGE_ROWS = 10000
_USAGE_ROWS_PER_CHUNK = 500
_USAGE_BUILDS = threading.BoundedSemaphore(2)


def _usage_body(head: dict, rows: list[dict]) -> Iterator[bytes]:
    yield json.dumps(head)[:-1].encode() + b', "rows": ['
    for start in range(0, len(rows), _USAGE_ROWS_PER_CHUNK):
        chunk = b",".join(
            AdoptionUsageRow.model_validate(row).model_dump_json().encode()
            for row in rows[start : start + _USAGE_ROWS_PER_CHUNK]
        )
        yield (b"," if start else b"") + chunk
    yield b"]}"


@router.get(
    "/usage",
    response_model=AdoptionUsageResponse,
    responses={
        404: {
            "description": "The adoption usage export is switched off on this instance.",
            "content": {
                "application/json": {
                    "example": {"detail": {"error": "adoption_usage_export_disabled", "message": "..."}}
                }
            },
        },
        429: {
            "description": "Two usage reports are being built; try again shortly.",
            "content": {"application/json": {"example": {"detail": {"error": "busy", "message": "..."}}}},
        },
    },
)
def adoption_usage(
    since: date,
    until: date | None = None,
    by: Literal["person", "day"] = "person",
    limit: int = Query(_USAGE_PAGE_ROWS, ge=1, le=_USAGE_PAGE_ROWS),
    after: str | None = None,
    user: dict = Depends(require_admin),
):
    """Every person's tokens, prompts, sessions and cost for the UTC calendar
    days ``since`` to ``until`` (both inclusive, at most 92 days; ``until``
    defaults to today). ``by=day`` returns one row per person and day. A
    person's numbers for a range ending today equal their ``top-users`` row
    for the same days; ``cost_usd`` is null when the usage cannot be priced.
    Rows are ordered by day and person; at most ``limit`` per call, and
    ``next_cursor``, passed as ``after``, reads the next page (null on the
    last one). ``429`` while two reports are being built, ``404`` while the
    adoption usage export switch is off."""
    if not switch_value("adoption_usage_export"):
        raise HTTPException(
            status_code=404,
            detail={"error": "adoption_usage_export_disabled", "message": "The usage export is switched off."},
        )
    today = datetime.now(UTC).date()
    until = until or today
    if max(since, until) > today:
        raise HTTPException(status_code=422, detail="since and until must not be after today (UTC)")
    if since > until:
        raise HTTPException(status_code=422, detail="since must not be after until")
    after_key = None if after is None else _usage_after(after, by)
    if (until - since).days >= _USAGE_MAX_DAYS:
        raise HTTPException(status_code=422, detail=f"the range is at most {_USAGE_MAX_DAYS} days")
    if not _USAGE_BUILDS.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail={"error": "busy", "message": "Two usage reports are being built. Try again shortly."},
        )
    try:
        start = datetime.combine(since, time.min, UTC)
        rows = _usage_day_page(start, until, after_key, limit) if by == "day" else None
        if rows is None:
            rows = _usage_report(start, until, by == "day")
            if after_key is not None:
                rows = [row for row in rows if _usage_key(row) > after_key]
    finally:
        _USAGE_BUILDS.release()
    page = rows[:limit]
    head = {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "by": by,
        "next_cursor": _usage_cursor(by, _usage_key(page[-1])) if len(rows) > limit else None,
    }
    log_safe(
        user_id=user.get("id") or "anonymous",
        action="adoption.usage_report",
        params={"since": head["since"], "until": head["until"], "by": by, "after": after, "rows": len(page)},
        result="success",
    )
    return StreamingResponse(_usage_body(head, page), media_type="application/json")


@router.get("/top-skills", response_model=AdoptionTopSkillsResponse)
def adoption_top_skills(
    window: str = Query("7d"),
    limit: int = Query(10, ge=1, le=100),
    _user: dict = Depends(require_admin),
):
    window = _norm_window(window)
    rows = usage_repo().adoption_top_skills(_cutoff(window), limit=limit)
    return {"window": window, "rows": rows}


class AdoptionHomeKind(BaseModel):
    item: Literal["number", "needs_you"]
    kind: str | None
    opens: int
    people: int


class AdoptionHomePerson(BaseModel):
    user_id: str | None
    name: str | None
    email: str | None
    days: int
    visits: int
    opens: int
    last_seen: str | None


class AdoptionHomeResponse(BaseModel):
    window: AdoptionWindow
    available: bool
    recording: bool
    people: int
    visits: int
    acted_people: int
    opens: int
    pins_added: int
    pins_removed: int
    kinds: list[AdoptionHomeKind]
    persons: list[AdoptionHomePerson]
    persons_truncated: bool


_NO_HOME_USAGE: dict = {
    "people": 0,
    "visits": 0,
    "acted_people": 0,
    "opens": 0,
    "pins_added": 0,
    "pins_removed": 0,
    "kinds": [],
    "persons": [],
    "persons_truncated": False,
}

_HOME_PERSONS_CAP = 500
_HOME_SEARCH_CHARS = 200


def _folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _home_matches(user: dict, terms: list[str]) -> bool:
    haystack = _folded(f"{user.get('name') or ''} {user.get('email') or ''}")
    return all(term in haystack for term in terms)


def _home_persons(rows: list[dict], users: list[dict]) -> list[dict]:
    by_hash = {emit.person_id_for(u["email"]): u for u in users if u.get("email")}
    named = []
    for r in rows:
        u = by_hash.get(r["person_id"]) or {}
        named.append(
            {
                "user_id": u.get("id"),
                "name": u.get("name"),
                "email": u.get("email"),
                "days": r["days"],
                "visits": r["visits"],
                "opens": r["opens"],
                "last_seen": r["last_at"].isoformat() if r["last_at"] else None,
            }
        )
    return named


@router.get("/home", response_model=AdoptionHomeResponse)
def adoption_home(
    window: str = Query("7d"),
    q: str = Query(""),
    _user: dict = Depends(require_admin),
):
    """How people use Home in the window: who opened it and on how many days, who
    opened a number or a Needs you item from it, which kinds, and pins added or
    removed. Read from the product events: ``available`` is false on an instance
    without Postgres, where nothing is recorded, and ``recording`` is false while
    product events are off (rows recorded before still count). ``persons`` lists
    at most 500 people, most days on Home first; ``persons_truncated`` is true
    when more used Home in the window. ``q`` narrows ``persons`` to people whose
    name or e-mail contains every word, ignoring case and accents; the totals
    and kinds always cover everyone."""
    window = _norm_window(window)
    if not use_pg():
        return {"window": window, "available": False, "recording": False, **_NO_HOME_USAGE}
    users = users_repo().list_all()
    terms = _folded(q[:_HOME_SEARCH_CHARS]).split()
    only = (
        [emit.person_id_for(u["email"]) for u in users if u.get("email") and _home_matches(u, terms)] if terms else None
    )
    usage = product_events_repo().home_usage(_cutoff(window), _HOME_PERSONS_CAP, only=only)
    persons = usage["persons"]
    return {
        "window": window,
        "available": True,
        "recording": emit.enabled(),
        **usage,
        "persons": _home_persons(persons[:_HOME_PERSONS_CAP], users),
        "persons_truncated": len(persons) > _HOME_PERSONS_CAP,
    }


# ===========================================================================
# Per-user drill-down
# ===========================================================================


def _resolve(user_id: str) -> dict:
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    return target


@router.get("/users/{user_id}/kpis", response_model=AdoptionUserKpisResponse)
def adoption_user_kpis(
    user_id: str,
    window: str = Query("7d"),
    user: dict = Depends(require_admin),
):
    """One user's adoption numbers for the selected window.

    ``cost_usd`` comes from the shared read model, keyed on ``users.id`` — the
    same computation behind that user's own /me/activity, so the admin view and
    the analyst view of one person's spend cannot drift apart.

    Adoption counts also include legacy sessions with no user ID whose
    username matches the account's email local-part. Sessions with a different
    user ID belong to that account even when the username matches.
    Cost is available only for sessions that carry a user ID.
    ``cost_unpriced_sessions`` counts the other sessions by comparing the
    same query with and without the username fallback. A non-zero value
    means the displayed cost covers fewer sessions than the displayed tokens.
    ``upload_only`` is true
    when the person holds no telemetry token and none of their sessions
    received telemetry in the window (``null`` while the telemetry off
    notice switch is off).
    """
    window = _norm_window(window)
    target = _resolve(user_id)
    username = _username_for_user(target)
    # ONE cutoff for both reads. `_cutoff` reads the clock, so calling it
    # twice put the second boundary a few milliseconds later, and a session
    # started in between counted in the first aggregate but not the second —
    # reporting an id-bearing session as unpriced (Devin Review on #2375).
    cutoff = _cutoff(window)
    k = usage_repo().adoption_user_kpis(cutoff, user_id, username)
    # `username=""` cannot match a stored username, so this is the same read
    # restricted to rows that carry a user_id — exactly what pricing covers.
    id_only = usage_repo().adoption_user_kpis(cutoff, user_id, "")
    connector_calls = sum(row["calls"] for row in _connector_calls(cutoff) if row["user_id"] == user_id)
    unpriced = max(0, int(k.get("sessions") or 0) - int(id_only.get("sessions") or 0))
    # A count alone cannot tell a trivial legacy session from an expensive one,
    # so the card would warn identically about $0.001 and $40 (Devin Review on
    # #2375). The token magnitude comes from the same pair of reads.
    unpriced_tokens = max(0, int(k.get("tokens") or 0) - int(id_only.get("tokens") or 0))
    unattributed_prompts = max(0, int(k.get("prompts") or 0) - int(id_only.get("prompts") or 0))
    usage = _usage([user_id], cutoff)
    _audit(user, "adoption.user_kpis", {"window": window, "target": user_id})
    return {
        "window": window,
        "user_id": user_id,
        "username": username,
        "email": target.get("email"),
        "active_hours": _hours(k["active_seconds"]),
        "wall_hours": _hours(k["wall_seconds"]),
        "connector_calls": connector_calls,
        "cost_unpriced_sessions": unpriced,
        "cost_unpriced_tokens": unpriced_tokens,
        **k,
        "tokens": k["tokens"] if usage is None else usage[user_id]["total"] + unpriced_tokens,
        "prompts": k["prompts"] if usage is None else usage[user_id]["prompts"] + unattributed_prompts,
        "cost_usd": None if usage is None else usage_stats.summed_cost([usage[user_id]]),
        "upload_only": (upload_only([user_id], cutoff) or {}).get(user_id),
    }


@router.get("/users/{user_id}/series", response_model=AdoptionUserSeriesResponse)
def adoption_user_series(
    user_id: str,
    _user: dict = Depends(require_admin),
):
    target = _resolve(user_id)
    username = _username_for_user(target)
    start = _trend_start()
    repo = usage_repo()
    days = _build_series(
        repo.adoption_user_sessions_series(start, user_id, username),
        repo.adoption_user_events_series(start, user_id, username),
        start,
        _connector_by_day(
            _connector_calls(datetime.combine(start, datetime.min.time(), UTC)),
            user_id,
        ),
        _turn_days(user_id, start),
        per_user=True,
    )
    return {"start_date": start.isoformat(), "days": days}


@router.get("/users/{user_id}/top-skills", response_model=AdoptionUserTopSkillsResponse)
def adoption_user_top_skills(
    user_id: str,
    window: str = Query("7d"),
    limit: int = Query(10, ge=1, le=100),
    _user: dict = Depends(require_admin),
):
    window = _norm_window(window)
    target = _resolve(user_id)
    username = _username_for_user(target)
    rows = usage_repo().adoption_user_top_skills(_cutoff(window), user_id, username, limit=limit)
    return {"window": window, "rows": rows}


@router.get("/users/{user_id}/top-tools", response_model=AdoptionUserTopToolsResponse)
def adoption_user_top_tools(
    user_id: str,
    window: str = Query("7d"),
    limit: int = Query(10, ge=1, le=100),
    _user: dict = Depends(require_admin),
):
    window = _norm_window(window)
    target = _resolve(user_id)
    username = _username_for_user(target)
    rows = usage_repo().adoption_user_top_tools(_cutoff(window), user_id, username, limit=limit)
    return {"window": window, "rows": rows}
