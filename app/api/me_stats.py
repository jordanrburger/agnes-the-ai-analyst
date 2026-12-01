"""Self-scoped Stats endpoints for /me/stats — the analyst's own
analytics dashboard.

Four tabs, four endpoints, all gated by ``get_current_user`` so a
caller can only see their own data:

- ``GET /api/me/stats/sessions?limit=&offset=`` — paginated session
  list joined from ``usage_session_summary`` (post-processor) with a
  filesystem scan of un-processed JSONL (matches the admin
  ``list_user_sessions`` shape).
- ``GET /api/me/stats/tokens?days=30`` — daily token series + by-model
  breakdown + top-10 biggest sessions. Powers the Tokens tab chart.
- ``GET /api/me/stats/queries?cursor_ts=&cursor_id=&limit=`` —
  ``audit_log`` rows where ``action LIKE 'query.%'`` (BQ + local
  DuckDB queries) for this user. Cursor-paginated (keyset on
  ``(timestamp, id)``).
- ``GET /api/me/stats/sync?cursor_ts=&cursor_id=&limit=`` —
  ``audit_log`` rows where action is ``sync.*`` or ``manifest.*``,
  plus the user's ``last_pull_at`` for prominent header rendering.

Identity key: every self-scoped read filters on ``users.id``. The
session pipeline writes that id into ``usage_session_summary.user_id``
while ``username`` holds the display email (since v60,
``services/session_pipeline/runner.py``) — filtering ``username`` with
an id matched nothing and rendered zero in every panel. Rows predating
the v45 ``user_id`` column carry no id and stay out of self-views; they
remain visible in the admin session browser, which also matches on
``username``.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.session_sensitivity_models import CategoryScore, rating_out
from app.auth.dependencies import _get_db, get_current_user
from app.cursor import MAX_OFFSET
from app.services import usage_stats
from app.switches import switch_value
from src.access_policy import PolicyError
from src.audit_helpers import log_safe
from src.repositories import (
    audit_repo,
    users_repo,
)
from src.session_telemetry.stored import owned_stored_keys
from src.source_access.principal import is_view_as

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/me/stats", tags=["me"])


class SelfSessionRow(BaseModel):
    session_file: str
    session_id: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    active_seconds: float | None = None
    wall_seconds: float | None = None
    user_messages: int | None = None
    tool_calls: int | None = None
    tool_errors: int | None = None
    mcp_calls: int | None = None
    subagent_dispatches: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    tokens_total: int
    primary_model: str | None = None
    processed: bool
    download_url: str | None = None
    sensitivity: str | None = None
    restricted_by_you: bool = False
    restrictable: bool = False
    rated_at: str | None = None
    scores: dict[str, CategoryScore] = {}


class SelfSessionsResponse(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[SelfSessionRow]
    sensitivity_enabled: bool = False


class TokenDay(BaseModel):
    day: str
    input: int
    output: int
    cache_read: int
    cache_creation: int
    sessions: int
    total: int


class TokenModelRow(BaseModel):
    model: str | None = None
    input: int
    output: int
    cache_read: int
    cache_creation: int
    total: int
    sessions: int | None = None
    turns: int | None = None
    grain: Literal["session", "turn"] | None = None
    cost_usd: float | None = None
    cost_label: str | None = None


class TokenTopSession(BaseModel):
    session_file: str
    session_id: str | None = None
    started_at: str | None = None
    primary_model: str | None = None
    input: int
    output: int
    cache_read: int
    cache_creation: int
    total: int
    cost_usd: float | None = None


class TokenTotals(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_creation: int
    total: int
    sessions: int
    cost_usd: float | None = None
    cost_complete: bool | None = None


class SelfTokensResponse(BaseModel):
    days: int
    daily: list[TokenDay]
    by_model: list[TokenModelRow]
    top_sessions: list[TokenTopSession]
    totals: TokenTotals


class AuditEventRow(BaseModel):
    id: str | None = None
    timestamp: str | None = None
    action: str | None = None
    resource: str | None = None
    result: str | None = None
    duration_ms: int | None = None
    params: Any = None
    client_kind: str | None = None


class AuditCursor(BaseModel):
    timestamp: str | None = None
    id: str | None = None


class SelfAuditResponse(BaseModel):
    limit: int
    rows: list[AuditEventRow]
    next_cursor: AuditCursor | None = None


class SelfSyncResponse(SelfAuditResponse):
    last_pull_at: str | None = None


class ActivityDay(BaseModel):
    day: str
    label: str
    sessions: int
    prompts: int


class ActivityCount(BaseModel):
    name: str
    count: int


class ActivityMilestone(BaseModel):
    threshold: int
    state: Literal["reached", "remaining", "too_far"]
    remaining: int | None = None


class ActivityPrompts(BaseModel):
    total: int
    prompted_sessions: int
    per_session: float | None = None


class ActivityClaudeAccounts(BaseModel):
    enterprise_org: int
    other_account: int
    no_account: int
    unknown: int


class ActivityStrip(BaseModel):
    days: int
    range_label: str
    active_days: int
    sessions: int
    pending_sessions: int
    claude_accounts: ActivityClaudeAccounts | None = None
    daily: list[ActivityDay]
    daily_available: bool
    tools_explored: int
    top_tools: list[ActivityCount]
    top_resources: list[ActivityCount]
    tools_per_session: float | None = None
    distinct_resources: int
    resources_sampled: bool
    milestones: list[ActivityMilestone]
    prompts: ActivityPrompts


class LeaderboardRow(BaseModel):
    rank: int
    display_name: str
    team_label: str
    tokens: int
    prompts: int
    active_days: int
    is_me: bool
    enterprise: bool = False
    seat_tokens: int | None = None


class LeaderboardTeam(BaseModel):
    name: str
    display_name: str
    initials: str
    members: int
    active_members: int
    tokens: int
    participation_pct: int


class ActivityLeaderboard(BaseModel):
    state: Literal["unavailable", "empty", "ready"]
    rows: list[LeaderboardRow]
    top_count: int | None = None
    teams: list[LeaderboardTeam]
    with_seat: bool = False


class SkillUsageRow(BaseModel):
    skill: str
    author: str
    invocations: int
    users: int


class SkillContributionWeek(BaseModel):
    week_start: str
    label: str
    new: int
    updates: int


class SkillContributor(BaseModel):
    author: str
    new: int
    updates: int


class ActivitySkills(BaseModel):
    state: Literal["unavailable", "empty", "ready"]
    top_skills: list[SkillUsageRow]
    weeks: list[SkillContributionWeek]
    contributors: list[SkillContributor]


class ActivitySummaryResponse(BaseModel):
    days: int
    period_days_choices: list[int]
    last_session_upload_at: str | None = None
    strip: ActivityStrip
    upload_only: bool | None = None
    leaderboard: ActivityLeaderboard | None = None
    skills: ActivitySkills | None = None


def _uploaded_sessions_dir(user_id: str) -> Path:
    """``${DATA_DIR}/user_sessions/<user_id>`` — where ``agnes push``
    deposits JSONL files.  Mirrors ``app.web.router.profile_sessions_page``.
    """
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    return data_dir / "user_sessions" / user_id


def _since(days: int | None) -> datetime | None:
    """`?days=N` → the UTC cutoff, or None for the unbounded (legacy) read.

    The Activity center applies ONE period to every block on the page, so its
    detail reads take the same `days` the strip and leaderboard use — and the
    same boundary: ``period_start`` is a calendar-day start (today plus the
    N-1 days before it, UTC), so a session the strip counts on the window's
    first day is also a row here. Omitted keeps the pre-period behaviour for
    older callers."""
    # Tests call these handlers directly, so `days` may arrive as the unfilled
    # `Query(...)` default rather than an int — treat anything but a positive
    # int as "no window".
    if not isinstance(days, int) or days <= 0:
        return None
    from app.services.activity_summary import period_start

    return period_start(days)


def _on_or_after(value, since: datetime | None) -> bool:
    """True when a row's timestamp (datetime or ISO text) is inside the window."""
    if since is None:
        return True
    if value is None:
        return False
    if not hasattr(value, "tzinfo"):
        try:
            value = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return False
    if value.tzinfo is None:
        from datetime import UTC

        value = value.replace(tzinfo=UTC)
    return value >= since


@router.get("/sessions", response_model=SelfSessionsResponse)
def list_self_sessions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    days: int | None = Query(
        None, ge=1, le=365, description="Only sessions started or ended in the last N calendar days (UTC)"
    ),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Paginated session list for the calling user.

    Joins ``usage_session_summary`` (processed=true) with a filesystem
    scan of un-processed JSONL so a session appears immediately even
    before the UsageProcessor runs; ``processed`` is false until it has.
    Each row carries a ``download_url`` when the uploaded JSONL exists in
    ``${DATA_DIR}/user_sessions/<user_id>/``.
    """
    user_id: str = user["id"]
    # Both ingestion layouts, same as the admin endpoints (#640): the legacy
    # collector writes under the email LOCAL-PART, the upload API under
    # users.id — scanning one of them hid the other's sessions from the
    # self-service list until the usage processor indexed them. The scan
    # itself is `usage_stats.pending_session_files` (honours
    # ``SESSION_DATA_DIR`` / ``AGNES_SESSION_DATA_DIR``), shared with the
    # Activity center's strip.
    email_local = (user.get("email") or "").split("@")[0]

    try:
        rows_db = usage_stats.sessions_for_user(user_id)
    except Exception:
        rows_db = []

    processed: dict[str, dict] = {}
    for d in rows_db:
        for k in ("started_at", "ended_at"):
            v = d.get(k)
            if v is not None and hasattr(v, "isoformat"):
                d[k] = v.isoformat()
        d["tokens_total"] = (
            int(d.get("input_tokens") or 0)
            + int(d.get("output_tokens") or 0)
            + int(d.get("cache_read_tokens") or 0)
            + int(d.get("cache_creation_tokens") or 0)
        )
        d["processed"] = True
        # Dedup key: BASENAME of ``session_file``. The session-pipeline
        # runner writes ``session_file = f"{dir_name}/{filename}"`` — the
        # upload directory, i.e. the user_id, NOT the ``username`` column —
        # while the filesystem scan below walks bare filenames. Keying by
        # basename makes both views agree without normalizing the stored
        # column.
        processed[Path(d["session_file"]).name] = d

    all_rows: list[dict] = list(processed.values())
    # Unprocessed uploads, from the ONE scanner the Activity center's strip
    # also reads (`usage_stats.pending_session_files`): aware-UTC mtimes, so
    # the `days` window below places them on the same instant the processed
    # row will carry once the usage processor indexes them.
    for pending in usage_stats.pending_session_files(user_id, email_local, set(processed)):
        all_rows.append(
            {
                "session_file": pending["session_file"],
                "session_id": pending["session_id"],
                "started_at": pending["started_at"].isoformat(),
                "ended_at": None,
                "active_seconds": 0,
                "wall_seconds": 0,
                "user_messages": 0,
                "tool_calls": 0,
                "tool_errors": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "tokens_total": 0,
                "primary_model": None,
                "processed": False,
            }
        )

    since = _since(days)
    if since is not None:
        all_rows = [
            r for r in all_rows if _on_or_after(r.get("started_at"), since) or _on_or_after(r.get("ended_at"), since)
        ]
    all_rows.sort(
        key=lambda r: r.get("started_at") or "",
        reverse=True,
    )
    total = len(all_rows)
    page = all_rows[offset : offset + limit]
    uploaded_dir = _uploaded_sessions_dir(user_id)
    uploaded_names: set[str] = set()
    if uploaded_dir.is_dir():
        uploaded_names = {p.name for p in uploaded_dir.glob("*.jsonl") if ".." not in p.name}
    stored_keys: set[str] = set()
    if switch_value("telemetry_session_download"):
        stored_keys = owned_stored_keys(
            (
                r.get("session_file", "")
                for r in page
                if Path(r.get("session_file", "")).name not in uploaded_names
                and Path(r.get("session_file", "")).parent.name in ("telemetry", user_id)
            ),
            user_id,
        )
    for row in page:
        fname = Path(row.get("session_file", "")).name
        if fname in uploaded_names or row.get("session_file") in stored_keys:
            row["download_url"] = f"/profile/sessions/{fname}"
        else:
            row["download_url"] = None

    sensitivity_enabled = _attach_sensitivity(page, user_id, show_scores=not is_view_as(user))
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "rows": page,
        "sensitivity_enabled": sensitivity_enabled,
    }


def _attach_sensitivity(rows: list[dict], user_id: str, *, show_scores: bool) -> bool:
    from app.auth.session_sensitivity import held_back_threads
    from app.instance_config import get_session_sensitivity_config
    from src.repositories import RequiresPostgresBackend, session_classification_repo

    if get_session_sensitivity_config() is None:
        return False
    thread_ids = [str(row["session_id"]) for row in rows if row.get("session_id")]
    try:
        held = held_back_threads("analyst", thread_ids)
        repo = session_classification_repo()
        decisions = repo.effective_decisions("analyst", list(held))
        stored = repo.rows_for_threads("analyst", thread_ids)
        analysed = repo.analysed_by_owner("analyst", thread_ids, user_id)
    except RequiresPostgresBackend:
        return False
    for row in rows:
        thread = str(row.get("session_id") or "")
        data = stored.get(thread)
        if thread in held:
            row["sensitivity"] = decisions.get(thread, "pending")
            row["restricted_by_you"] = bool(data and data.get("owner_restricted"))
        row["restrictable"] = thread in analysed
        if show_scores and data and data.get("user_id") == user_id and data.get("rated_at") is not None:
            rating = rating_out(data)
            row["rated_at"] = rating.rated_at
            row["scores"] = rating.categories
    return True


@router.get("/summary", response_model=ActivitySummaryResponse)
def get_activity_summary(
    days: str | None = Query(None, description="Period in days; one of 7, 30 or 90, anything else falls back to 30"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """The Activity center's header for the caller: the "Your activity" strip
    (active days, sessions, daily rhythm, tools, data, milestones, prompts),
    the switch-gated community leaderboard (``null`` when the switch is off),
    the time of the caller's last ``agnes push`` session upload, and
    ``upload_only``: true when the caller holds no telemetry token and none
    of their sessions received telemetry in the period, so only
    sessions uploaded from their Agnes workspace are counted (``null`` while
    the telemetry off notice switch is off). A leaderboard that names other
    people is audited as ``usage.leaderboard_view``. When the caller may read
    other people's Claude Enterprise seat rows (the same package grant and row
    policy as ``/claude-enterprise``), each person's tokens outside Claude Code
    from the seat data are added to their ranking tokens, a seat user with no
    Claude Code telemetry ranks too, and a row says ``enterprise`` and its
    ``seat_tokens``."""
    from app.services.activity_summary import (
        PERIOD_DAYS_CHOICES,
        build_activity_leaderboard,
        build_activity_skills,
        build_activity_strip,
        last_session_upload_at,
        period_start,
        record_leaderboard_view,
        resolve_period_days,
    )
    from app.services.claude_enterprise_activity import read_seat_tokens_by_email
    from src.session_telemetry.upload_only import upload_only

    period_days = resolve_period_days(days)
    user_id: str = user["id"]
    strip = build_activity_strip(user_id, period_days, username=(user.get("email") or "").split("@")[0] or None)
    leaderboard = build_activity_leaderboard(
        user_id, period_days, lambda: read_seat_tokens_by_email(user, period_days, conn)
    )
    skills = build_activity_skills(period_days)
    record_leaderboard_view(user_id, period_days, leaderboard, skills)
    stamp = last_session_upload_at(user_id)
    return {
        "days": period_days,
        "period_days_choices": list(PERIOD_DAYS_CHOICES),
        "last_session_upload_at": stamp.isoformat() if hasattr(stamp, "isoformat") else stamp,
        "strip": strip,
        "upload_only": (upload_only([user_id], period_start(period_days)) or {}).get(user_id),
        "leaderboard": leaderboard,
        "skills": skills,
    }


class EnterpriseScope(BaseModel):
    people: int
    only_you: bool
    first_day: str | None = None
    last_day: str | None = None
    synced_at: str | None = None


class EnterpriseProduct(BaseModel):
    product: str | None = None
    tokens: int | None
    requests: int | None
    counted_by_otel: bool


class EnterpriseLeader(BaseModel):
    rank: int
    display_name: str
    team_label: str
    tokens: int
    requests: int
    claude_code_tokens: int
    active_days: int
    is_me: bool


class EnterpriseTeam(BaseModel):
    name: str
    display_name: str
    initials: str
    seat_users: int
    tokens: int
    requests: int


class EnterpriseLeaderboard(BaseModel):
    rows: list[EnterpriseLeader]
    top_count: int
    teams: list[EnterpriseTeam]


class EnterpriseUsage(EnterpriseScope):
    tokens_outside_claude_code: int | None
    products: list[EnterpriseProduct]
    leaderboard: EnterpriseLeaderboard | None = None


class EnterpriseCount(BaseModel):
    metric: str
    value: int | None


class EnterpriseEngagement(EnterpriseScope):
    counts: list[EnterpriseCount]


class ClaudeEnterpriseActivityResponse(BaseModel):
    days: int
    usage: EnterpriseUsage | None = None
    engagement: EnterpriseEngagement | None = None


@router.get("/claude-enterprise", response_model=ClaudeEnterpriseActivityResponse)
def get_claude_enterprise_activity(
    days: str | None = Query(None, description="Period in days; one of 7, 30 or 90, anything else falls back to 30"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Claude Enterprise seat usage and engagement for the Activity center:
    totals by product over the rows the caller's package grant and row policy
    allow. ``usage.leaderboard`` ranks the seat users those rows hold by tokens
    outside Claude Code, with team totals, when the leaderboard is on and the
    rows are not only the caller's own; it is ``null`` otherwise, when no seat
    has usage outside Claude Code in the period, or when a row policy masks a
    column the ranking uses. ``usage`` and ``engagement`` are ``null`` when the
    caller cannot read that table or it has not synced yet. A read that returns
    either is audited as ``usage.claude_enterprise_view``."""
    from app.services.activity_summary import resolve_period_days
    from app.services.claude_enterprise_activity import read_claude_enterprise_activity

    period_days = resolve_period_days(days)
    try:
        found = read_claude_enterprise_activity(user, period_days, conn)
    except PolicyError as exc:
        raise HTTPException(status_code=500, detail={"reason": "policy_error", "table": exc.table_id}) from exc
    if found["table_ids"]:
        log_safe(
            user_id=str(user["id"]),
            action="usage.claude_enterprise_view",
            resource="claude_enterprise_usage",
            params={
                "days": period_days,
                "tables": found["table_ids"],
                "leaderboard_rows": len(((found["usage"] or {}).get("leaderboard") or {}).get("rows") or []),
            },
            result="success",
        )
    return {"days": period_days, "usage": found["usage"], "engagement": found["engagement"]}


# ---------------------------------------------------------------------------
# Tokens tab
# ---------------------------------------------------------------------------


@router.get("/tokens", response_model=SelfTokensResponse)
def get_tokens(
    days: int = Query(30, ge=1, le=365),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Token breakdown for the Tokens tab.

    Every block answers for the same window, the last *days* days: the
    daily series, the by-model breakdown, the top-10 biggest sessions (by
    total tokens) and the grand total. One period for the whole payload is
    what lets the Activity center put a single 7 / 30 / 90-day picker over
    all of it — a lifetime total under a period label contradicted the
    chart beside it. Each read scans the same per-user partition of
    ``usage_session_summary`` (filtered on ``user_id``; no secondary
    index — see ``src/db.py::_v94_to_v95`` for why).
    """
    user_id: str = user["id"]

    canonical = usage_stats.tokens_view(user_id, days)
    totals = {
        key: canonical[key]
        for key in ("input", "output", "cache_read", "cache_creation", "total", "sessions", "cost_usd", "cost_complete")
    }

    return {
        "days": days,
        "daily": canonical["daily"],
        "by_model": canonical["by_model"],
        "top_sessions": usage_stats.top_token_sessions(user_id, since_days=days),
        "totals": totals,
    }


# ---------------------------------------------------------------------------
# Data access tab (BQ + DuckDB queries)
# ---------------------------------------------------------------------------


@router.get("/queries", response_model=SelfAuditResponse)
def list_self_queries(
    limit: int = Query(50, ge=1, le=200),
    cursor_ts: datetime | None = None,
    cursor_id: str | None = None,
    days: int | None = Query(None, ge=1, le=365, description="Only events in the last N days"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Audit-log rows where ``action LIKE 'query.%'`` for the caller.

    Covers query.local (DuckDB on parquet), query.hybrid (BQ + local
    join), query.remote (BQ direct), and query.internal (admin
    internal queries that get attributed to the actor). Cursor
    pagination on (timestamp, id) so streams under concurrent
    writes don't double-render rows.
    """
    cursor = (cursor_ts, cursor_id) if cursor_ts and cursor_id else None
    rows, next_cursor = audit_repo().query(
        user_id=user["id"],
        action_prefix="query.",
        since=_since(days),
        cursor=cursor,
        limit=limit,
    )
    return _audit_response(rows, next_cursor, limit)


# ---------------------------------------------------------------------------
# Sync activity tab
# ---------------------------------------------------------------------------


@router.get("/sync", response_model=SelfSyncResponse)
def list_self_sync_activity(
    limit: int = Query(50, ge=1, le=200),
    cursor_ts: datetime | None = None,
    cursor_id: str | None = None,
    days: int | None = Query(None, ge=1, le=365, description="Only events in the last N days"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Audit-log rows where action is ``sync.*`` or ``manifest.*``
    for the caller, plus ``users.last_pull_at`` for the header card.

    One repository read, filtered server-side on the caller AND the action
    set (``AuditRepository.query(user_id=…, action_in=[…])``), with the
    same keyset cursor the queries endpoint uses. It used to pull the
    newest N workspace-wide rows and filter to the caller in Python, so on
    a busy instance a member's own syncs fell off the page before they
    were even read (review of #2756).
    """
    cursor = (cursor_ts, cursor_id) if cursor_ts and cursor_id else None
    rows, next_cursor = audit_repo().query(
        user_id=user["id"],
        action_in=_sync_action_list(),
        since=_since(days),
        cursor=cursor,
        limit=limit,
    )

    row = users_repo().get_by_id(user["id"])
    last_pull_at = row.get("last_pull_at") if row else None

    return {
        "last_pull_at": last_pull_at.isoformat()
        if last_pull_at and hasattr(last_pull_at, "isoformat")
        else last_pull_at,
        **_audit_response(rows, next_cursor, limit),
    }


def _sync_action_list() -> list[str]:
    """The set of audit actions that surface on the Sync activity tab.

    Concrete known actions today:
    - ``sync.trigger`` — admin manually kicks a sync.
    - ``manifest.fetch`` — added in this PR; bumped on every
      ``GET /api/sync/manifest``.
    - ``session.upload`` — ``agnes push`` delivering a session file; the
      "pushed sessions" half of what the Workspace syncs view promises
      (review of #2756).

    Listed explicitly (vs. a prefix LIKE) so accidental future
    ``sync.*`` actions (e.g. an admin-only ``sync.config_change``)
    don't leak into the analyst-facing view without review.
    """
    return ["sync.trigger", "manifest.fetch", "session.upload"]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _audit_row_to_payload(row: dict) -> dict:
    """Convert a raw audit_log row dict to the JSON shape the Stats
    tabs render. Drops `correlation_id` (not useful per-user) and
    iso-stringifies the timestamp."""
    ts = row.get("timestamp")
    return {
        "id": row.get("id"),
        "timestamp": ts.isoformat() if ts and hasattr(ts, "isoformat") else ts,
        "action": row.get("action"),
        "resource": row.get("resource"),
        "result": row.get("result"),
        "duration_ms": row.get("duration_ms"),
        "params": row.get("params"),
        "client_kind": row.get("client_kind"),
    }


def _audit_response(rows: list[dict], next_cursor, limit: int) -> dict:
    """Shared shape for the queries and (alternate path) sync endpoints."""
    if next_cursor is not None:
        ts, cid = next_cursor
        nc = {
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else ts,
            "id": cid,
        }
    else:
        nc = None
    return {
        "limit": limit,
        "rows": [_audit_row_to_payload(r) for r in rows],
        "next_cursor": nc,
    }
