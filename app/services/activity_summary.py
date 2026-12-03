"""Server-rendered summaries for ``/me/activity``: the "Your activity" strip
and, behind the ``activity_leaderboard`` switch, the "A little friendly
competition" community section.

**Identity.** Every read keys on ``users.id``, same rule as
``app/services/usage_stats.py`` and ``app/api/me_stats.py``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from app.auth.group_sources import group_labels
from app.coordination import CoordinationUnavailable, coordination
from app.services.usage_stats import period_start as _period_start
from src.directory.resolve import NOT_IN_DIRECTORY, directory_enabled, unit_for
from src.person_labels import DELETED_USER
from src.repositories import (
    RequiresPostgresBackend,
    audit_repo,
    marketplace_contributions_repo,
    marketplace_plugins_repo,
    marketplace_registry_repo,
    store_entities_repo,
    usage_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.request_memo import ensure_request_memo
from src.store_naming import strip_archive_suffix, suffixed_name

logger = logging.getLogger(__name__)

#: The only accepted ``?days=`` values for the period selector. This is a
#: page query param, not a validated API contract, so an unrecognised or
#: missing value silently falls back to :data:`DEFAULT_PERIOD_DAYS` rather
#: than erroring the page.
PERIOD_DAYS_CHOICES = (7, 30, 90)

#: The four detail views of "The record behind the numbers" — one segmented
#: control inside the card they switch, each a real URL (`?view=<key>`), so a
#: view is bookmarkable and the back button works. Keys are stable wire
#: values; the labels the page shows live in the template.
ACTIVITY_VIEWS = ("sessions", "tokens", "queries", "sync")
_LEGACY_VIEW_ALIASES = {"token": "tokens", "data": "queries", "syncs": "sync"}


def resolve_activity_view(raw: str | None) -> str:
    """Validate `?view=` (or the older `?tab=`) against the closed set; an
    unknown value falls back to the first view rather than echoing caller text."""
    key = (raw or "").strip().lower()
    key = _LEGACY_VIEW_ALIASES.get(key, key)
    return key if key in ACTIVITY_VIEWS else ACTIVITY_VIEWS[0]


DEFAULT_PERIOD_DAYS = 30

_CACHE_FRESH_SECONDS = 600
_CACHE_KEEP_SECONDS = 26 * 3600
_CACHE_REFRESH_LEASE_SECONDS = 300
_SELF_CACHE_FRESH_SECONDS = 60
_SELF_CACHE_KEEP_SECONDS = 600
_PREWARM_REFRESH_AFTER_SECONDS = 240
_CACHE_LOCKS_GUARD = threading.Lock()
_CACHE_LOCKS: dict[str, threading.Lock] = {}

#: Active-day milestones shown in the "Your activity" strip, ascending.
MILESTONES = (5, 10, 20)

#: How many query-event rows to scan for "distinct data packages/tables
#: read". Bounded rather than exhaustive — a heavier analyst undercounts
#: slightly past this many queries in the window, which is an acceptable
#: trade for not adding a dedicated aggregate read.
_QUERY_EVENTS_SCAN_LIMIT = 500

#: How many rows "Your go-to toolkit" lists per column (tools / data), and
#: how many tool rows to read — the read is bounded so its LENGTH can stand
#: as "tools explored" without a second aggregate.
_TOOLKIT_TOP_N = 4
_TOOLS_SCAN_LIMIT = 200

_LEADERBOARD_TOP_N = 10

_TEAM_MIN_MEMBERS = 5
OTHER_TEAM = "Other"

_SKILLS_TOP_N = 10
_SKILLS_MIN_USERS = 3
_CONTRIBUTORS_TOP_N = 10
UNKNOWN_AUTHOR = "Unknown"


#: Re-exported: the one window boundary every ``days`` read shares — see
#: ``app.services.usage_stats.period_start``. Imported here so this module's
#: callers (and tests) keep one name for it.
period_start = _period_start


def resolve_period_days(raw: str | None) -> int:
    """Parse and validate ``?days=``, falling back to the default on
    anything that isn't one of :data:`PERIOD_DAYS_CHOICES`."""
    if raw is None:
        return DEFAULT_PERIOD_DAYS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_PERIOD_DAYS
    return value if value in PERIOD_DAYS_CHOICES else DEFAULT_PERIOD_DAYS


def _tool_label(raw: str) -> str:
    """A tool name a person would say. MCP tools arrive as
    ``mcp__<server>__<tool>``; show ``<server> · <tool>``. Anything else
    (``Read``, ``Bash``, a skill) is already a name."""
    name = (raw or "").strip()
    if name.startswith("mcp__"):
        parts = [p for p in name.split("__")[1:] if p]
        if len(parts) >= 2:
            return f"{parts[0]} · {' '.join(parts[1:])}".replace("_", " ")
        if parts:
            return parts[0]
    return name or "unknown tool"


def _resource_label(raw: str) -> str:
    """The audit trail's ``resource`` for a query — ``table:<id>[,<id>…]`` or
    ``adhoc`` — as the thing the reader queried."""
    res = (raw or "").strip()
    if res == "adhoc":
        return "Ad-hoc SQL"
    if res.startswith("table:"):
        return res[len("table:") :].replace(",", ", ")
    return res


def _distinct_tables(by_resource: Counter) -> set[str]:
    """The table ids behind the audit trail's query ``resource`` values:
    ``table:<id>[,<id>…]`` contributes each id, ``adhoc`` contributes
    nothing, and any other value counts as one thing read."""
    tables: set[str] = set()
    for res in by_resource:
        name = (res or "").strip()
        if not name or name == "adhoc":
            continue
        if name.startswith("table:"):
            tables.update(t.strip() for t in name[len("table:") :].split(",") if t.strip())
        else:
            tables.add(name)
    return tables


def _range_label(start: date, end: date) -> str:
    """``24 Aug – 23 Sep 2026``, or ``1 – 23 Sep 2026`` inside one month."""
    if start.year != end.year:
        return f"{start.day} {start.strftime('%b %Y')} – {end.day} {end.strftime('%b %Y')}"
    if start.month != end.month:
        return f"{start.day} {start.strftime('%b')} – {end.day} {end.strftime('%b %Y')}"
    return f"{start.day} – {end.day} {end.strftime('%b %Y')}"


def _milestone_rows(active_days: int, period_days: int) -> list[dict]:
    """One row per milestone in :data:`MILESTONES`: ``reached`` once active
    days meets the threshold, ``remaining`` with the days still needed, or
    ``too_far`` when the threshold cannot possibly be reached within the
    selected period (e.g. 20 active days over a 7-day window) — the caller
    is told to choose a longer range rather than shown a countdown that can
    never finish."""
    rows = []
    for threshold in MILESTONES:
        if threshold > period_days:
            rows.append({"threshold": threshold, "state": "too_far", "remaining": None})
        elif active_days >= threshold:
            rows.append({"threshold": threshold, "state": "reached", "remaining": 0})
        else:
            rows.append({"threshold": threshold, "state": "remaining", "remaining": threshold - active_days})
    return rows


def _claude_accounts(user_id: str, since: datetime, failed: list[str]) -> dict[str, int] | None:
    from src.repositories import use_pg
    from src.session_telemetry.account import ACCOUNT_KINDS

    if not use_pg():
        return None
    try:
        found = usage_repo().sessions_by_claude_account(user_id, since)
    except Exception:
        logger.warning("could not read Claude account split for %s", user_id, exc_info=True)
        failed.append("claude_accounts")
        return None
    counts = {kind: found.get(kind, 0) for kind in ACCOUNT_KINDS}
    counts["unknown"] = sum(n for kind, n in found.items() if kind not in ACCOUNT_KINDS)
    return counts


def build_activity_strip(
    user_id: str, period_days: int, username: str | None = None, *, failed: list[str] | None = None
) -> dict:
    """The caller's own "Your activity" strip for ``[now - period_days,
    now)``: active days, sessions, the tools and data they reached for,
    milestones, prompt counts and a per-day series.

    ``username`` is the email local part — used only to find this account's
    unprocessed uploads (the legacy collector writes under it). Every
    aggregate here keys on ``user_id`` alone; a local part can be shared by
    two accounts, so it is never a match key for another person's rows.

    Best-effort like this page's existing ``last_session_upload_at``: a read
    failure degrades to the all-zero shape rather than taking the page down.
    """
    since = period_start(period_days)
    failed = [] if failed is None else failed

    day_rows: list[dict[str, Any]] | None = None
    try:
        rows, day_rows = usage_repo().summary_activity_strip(user_id, since)
    except Exception:
        logger.warning("could not read summary_activity_strip for %s", user_id, exc_info=True)
        failed.append("active_days")
        rows = []
    mine: dict[str, Any] = rows[0] if rows else {}
    active_days = int(mine.get("active_days", 0) or 0)
    sessions = int(mine.get("sessions", 0) or 0)
    prompts = int(mine.get("prompts", 0) or 0)
    prompted_sessions = int(mine.get("prompted_sessions", 0) or 0)
    tools_used = int(mine.get("tools_used", 0) or 0)

    distinct_resources = 0
    resources_sampled = False
    top_resources: list[dict[str, Any]] = []
    try:
        query_rows, _next_cursor = audit_repo().query(
            user_id=user_id,
            action_prefix="query.",
            since=since,
            limit=_QUERY_EVENTS_SCAN_LIMIT,
        )
        # The read is bounded (`_QUERY_EVENTS_SCAN_LIMIT`); when it fills up,
        # the count is a sample of the newest queries and the card says so.
        resources_sampled = len(query_rows) >= _QUERY_EVENTS_SCAN_LIMIT
        by_resource = Counter(r.get("resource") for r in query_rows if r.get("resource"))
        # "Distinct tables": a `table:a,b` target is two tables, `adhoc` is
        # none — counting targets called a two-table join one table and an
        # ad-hoc statement a table (review of #2756). The toolkit list
        # below keeps the per-target counts, which is what it labels.
        distinct_resources = len(_distinct_tables(by_resource))
        top_resources = [
            {"name": _resource_label(res), "count": n} for res, n in by_resource.most_common(_TOOLKIT_TOP_N)
        ]
    except Exception:
        logger.warning("could not read query events for %s", user_id, exc_info=True)
        failed.append("query_events")

    # The tools the caller's sessions actually called, most used first. Read
    # from the per-call event rows the usage processor writes, so — unlike the
    # summed `distinct_tools` column — this IS a distinct count across the
    # window, and its length is "tools explored".
    top_tools: list[dict[str, Any]] = []
    try:
        # Match on the ACCOUNT only. The repository read also accepts a
        # username, and matching the email local part would fold in another
        # account that shares it (alice@a.example and alice@b.example on one
        # instance) — a personal panel must never show someone else's tools
        # (review of #2756). Passing the id in the username slot keeps
        # the read to rows stamped with this account either way: the upload
        # API's layout stamps `username` with the user id itself.
        tool_rows = usage_repo().adoption_user_top_tools(since, user_id, user_id, limit=_TOOLS_SCAN_LIMIT)
        top_tools = [{"name": _tool_label(r["tool_name"]), "count": int(r["invocations"])} for r in tool_rows]
    except Exception:
        logger.warning("could not read top tools for %s", user_id, exc_info=True)
        failed.append("top_tools")
    tools_explored = len(top_tools)

    daily: list[dict[str, Any]] = []
    daily_available = False
    by_day: dict[str, dict[str, Any]] = {}
    # Uploaded sessions the usage processor has not indexed yet. They are in
    # the Sessions view already (`processed=False`), so the strip must not
    # call the period empty while the record below lists one; it reports them
    # as waiting rather than folding them into the processed counts, which
    # would double-count the moment the processor catches up (Devin Review on
    # #2756). Same scanner as the Sessions view, same UTC instants.
    pending_sessions = 0
    try:
        from app.services import usage_stats

        processed_rows = usage_stats.sessions_for_user(user_id)
        processed_names = {Path(str(r.get("session_file") or "")).name for r in processed_rows}
        pending_sessions = sum(
            1
            for pend in usage_stats.pending_session_files(user_id, username or "", processed_names)
            if pend["started_at"] >= since
        )
        by_day = {r["day"]: r for r in day_rows or []}
        daily_available = day_rows is not None
    except Exception:
        logger.warning("could not bucket sessions per day for %s", user_id, exc_info=True)
        failed.append("daily")
        by_day = {}

    today = datetime.now(UTC).date()
    for offset in range(period_days - 1, -1, -1):
        date_ = today - timedelta(days=offset)
        day = date_.isoformat()
        bucket = by_day.get(day, {})
        daily.append(
            {
                "day": day,
                "label": f"{date_.day} {date_.strftime('%b')}",
                "sessions": bucket.get("sessions", 0),
                "prompts": bucket.get("prompts", 0),
            }
        )

    claude_accounts = _claude_accounts(user_id, since, failed)

    start_date = since.date()
    end_date = datetime.now(UTC).date()
    return {
        "days": period_days,
        "range_label": _range_label(start_date, end_date),
        "active_days": active_days,
        "sessions": sessions,
        "pending_sessions": pending_sessions,
        "claude_accounts": claude_accounts,
        "daily": daily,
        "daily_available": daily_available,
        "tools_explored": tools_explored,
        "top_tools": top_tools[:_TOOLKIT_TOP_N],
        "top_resources": top_resources,
        # `tools_used` sums each session's own distinct-tool count, so across a
        # window it is NOT a distinct count — two sessions that each used the
        # same three tools sum to six. Shown as a per-session average, which the
        # summed column does support honestly.
        "tools_per_session": round(tools_used / sessions, 1) if sessions else None,
        "distinct_resources": distinct_resources,
        "resources_sampled": resources_sampled,
        "milestones": _milestone_rows(active_days, period_days),
        "prompts": {
            "total": prompts,
            "prompted_sessions": prompted_sessions,
            # Averaged over the sessions that contain a prompt, as the card says
            # — a silent session would only water the figure down.
            "per_session": round(prompts / prompted_sessions, 1) if prompted_sessions else None,
        },
    }


def _display_name(info: dict | None, fallback_id: str) -> str:
    if info is None:
        return DELETED_USER
    name = (info.get("name") or "").strip()
    if name:
        return name
    email = info.get("email") or ""
    if email:
        return email.split("@")[0]
    return fallback_id


def _leaderboard_key(row: dict) -> tuple[int, int, int]:
    return (row["tokens"], row["prompts"], row["active_days"])


def ranked(rows: list[dict], key: Callable[[dict], tuple] = _leaderboard_key) -> list[dict]:
    ordered = []
    rank = 0
    prev: Any = object()
    for position, row in enumerate(sorted(rows, key=key, reverse=True), start=1):
        if key(row) != prev:
            rank = position
            prev = key(row)
        ordered.append({**row, "rank": rank})
    return ordered


def team_display(name: str) -> tuple[str, str]:
    """Display a directory group address without changing its stored identity."""
    name = group_labels.group_label(name)
    local, at, domain = name.partition("@")
    parts = local.split("_", 2)
    label = name
    words = name.split()
    if at and domain and "@" not in domain and len(parts) == 3 and parts[0].lower() == "grp" and parts[1]:
        team = [word for word in re.split(r"[_\-\s]+", parts[2]) if word]
        if team:
            acronyms = {"ai", "api", "bi", "crm", "hr", "hris", "it", "qa", "ui", "ux"}
            words = [word.upper() if word.lower() in acronyms else word.lower() for word in team]
            words[0] = words[0][0].upper() + words[0][1:]
            label = " ".join(words) + " group"
    initials = "".join(word[0] for word in words[:2]) if len(words) > 1 else (words[0][:2] if words else "")
    if label != name and len(words) == 1 and not words[0].isupper():
        initials = words[0][0]
    return label, initials.upper()


def _team_stats(name: str, member_ids: list[str], activity_by_user: dict[str, dict]) -> dict:
    display_name, initials = team_display(name)
    member_rows = [activity_by_user.get(uid, {}) for uid in member_ids]
    members = len(member_ids)
    active_members = sum(1 for r in member_rows if r.get("active_days", 0) > 0)
    return {
        "name": name,
        "display_name": display_name,
        "initials": initials,
        "members": members,
        "active_members": active_members,
        "tokens": sum(int(r.get("tokens", 0) or 0) for r in member_rows),
        "participation_pct": round(active_members / members * 100) if members else 0,
    }


def _leaderboard_rows_key(period_days: int) -> str:
    return f"activity:leaderboard_rows:{period_days}"


def _skills_key(period_days: int) -> str:
    return f"activity:skills:{period_days}"


_UNAVAILABLE = object()


class _Policy(NamedTuple):
    fresh_s: float
    keep_s: float


_LEADERBOARD_POLICY = _Policy(_CACHE_FRESH_SECONDS, _CACHE_KEEP_SECONDS)
_SELF_POLICY = _Policy(_SELF_CACHE_FRESH_SECONDS, _SELF_CACHE_KEEP_SECONDS)
_PREWARM_POLICY = _Policy(_PREWARM_REFRESH_AFTER_SECONDS, _CACHE_KEEP_SECONDS)


def _read_entry(
    key: str, since: datetime, policy: _Policy, dropped_key: str | None = None
) -> tuple[Any, bool] | object | None:
    try:
        raw, dropped = coordination().kv_get_many([key, dropped_key or key])
    except CoordinationUnavailable:
        logger.warning("could not read the cached rows", exc_info=True)
        return _UNAVAILABLE
    if raw is None:
        return None
    try:
        entry = json.loads(raw)
        computed_at = float(entry["computed_at"])
        if dropped_key and dropped is not None and computed_at < float(dropped):
            return None
        fresh = entry.get("since") == since.date().isoformat() and time.time() - computed_at < policy.fresh_s
        return entry["rows"], fresh
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.warning("ignoring an unreadable cached entry", exc_info=True)
        return None


def _store_entry(key: str, since: datetime, compute: Callable[[], Any], policy: _Policy) -> Any:
    started = time.time()
    rows = compute()
    entry = json.dumps({"since": since.date().isoformat(), "computed_at": started, "rows": rows})
    try:
        coordination().kv_set(key, entry, ttl_s=policy.keep_s)
    except (CoordinationUnavailable, TypeError):
        logger.warning("could not cache the rows", exc_info=True)
    return rows


def _refresh_entry(key: str, since: datetime, compute: Callable[[], Any], holder: str, policy: _Policy) -> None:
    try:
        _store_entry(key, since, compute, policy)
    except Exception:
        logger.warning("could not refresh the cached rows", exc_info=True)
    finally:
        try:
            coordination().lease_release(f"{key}:refresh", holder)
        except CoordinationUnavailable:
            logger.warning("could not release the refresh lease", exc_info=True)


def _take_refresh_lease(key: str) -> str | None:
    holder = uuid.uuid4().hex
    try:
        acquired = coordination().lease_acquire(f"{key}:refresh", holder, ttl_s=_CACHE_REFRESH_LEASE_SECONDS)
    except CoordinationUnavailable:
        logger.warning("could not take the refresh lease", exc_info=True)
        return None
    return holder if acquired else None


def _refresh_in_background(key: str, since: datetime, compute: Callable[[], Any], policy: _Policy) -> None:
    holder = _take_refresh_lease(key)
    if holder:
        threading.Thread(
            target=_refresh_entry,
            args=(key, since, compute, holder, policy),
            name="leaderboard-refresh",
            daemon=True,
        ).start()


def _cached_value(
    key: str,
    since: datetime,
    compute: Callable[[], Any],
    policy: _Policy = _LEADERBOARD_POLICY,
    dropped_key: str | None = None,
) -> Any:
    cached = _read_entry(key, since, policy, dropped_key)
    if cached is _UNAVAILABLE:
        return _store_entry(key, since, compute, policy)
    if cached is None:
        with _CACHE_LOCKS_GUARD:
            lock = _CACHE_LOCKS.setdefault(key, threading.Lock())
        with lock:
            cached = _read_entry(key, since, policy, dropped_key)
            if cached is None or cached is _UNAVAILABLE:
                return _store_entry(key, since, compute, policy)
    rows, fresh = cached
    if not fresh:
        _refresh_in_background(key, since, compute, policy)
    return rows


def _dropped_key(user_id: str) -> str:
    return f"activity:dropped:{user_id}"


def _cached_self(kind: str, user_id: str, days: int, compute: Callable[[], Any]) -> Any:
    if days not in PERIOD_DAYS_CHOICES:
        return compute()
    return _cached_value(
        f"activity:{kind}:{user_id}:{days}",
        period_start(days),
        compute,
        _SELF_POLICY,
        _dropped_key(user_id),
    )


class _DegradedStrip(Exception):
    def __init__(self, strip: dict) -> None:
        super().__init__("a strip read failed")
        self.strip = strip


def _strict_strip(user_id: str, period_days: int, username: str | None) -> dict:
    failed: list[str] = []
    strip = build_activity_strip(user_id, period_days, username, failed=failed)
    if failed:
        raise _DegradedStrip(strip)
    return strip


def build_cached_activity_strip(user_id: str, period_days: int, username: str | None = None) -> dict:
    try:
        return _cached_self("strip", user_id, period_days, lambda: _strict_strip(user_id, period_days, username))
    except _DegradedStrip as degraded:
        return degraded.strip


def build_cached_tokens(user_id: str, days: int) -> dict:
    from app.services.usage_stats import tokens_payload

    return _cached_self("tokens", user_id, days, lambda: tokens_payload(user_id, days))


def drop_user_activity_cache(user_id: str | None) -> None:
    if not user_id:
        return
    try:
        coordination().kv_set(
            _dropped_key(user_id),
            repr(time.time()),
            ttl_s=_SELF_CACHE_KEEP_SECONDS + _CACHE_REFRESH_LEASE_SECONDS,
        )
    except Exception:
        logger.warning("could not drop the cached activity of %s", user_id, exc_info=True)


def prewarm_activity_cache() -> dict[str, int]:
    from app.switches import switch_value

    attempted = 0
    if not switch_value("activity_leaderboard"):
        return {"attempted": attempted}
    skills_on = bool(switch_value("activity_skills"))
    for days in PERIOD_DAYS_CHOICES:
        since = period_start(days)
        entries = [(_leaderboard_rows_key(days), lambda s=since: usage_repo().summary_active_days_by_user(s))]
        if skills_on:
            entries.append((_skills_key(days), lambda s=since: _compute_activity_skills(s)))
        for key, compute in entries:
            cached = _read_entry(key, since, _PREWARM_POLICY)
            if cached is _UNAVAILABLE or (isinstance(cached, tuple) and cached[1]):
                continue
            holder = _take_refresh_lease(key)
            if holder:
                _refresh_entry(key, since, compute, holder, _LEADERBOARD_POLICY)
                attempted += 1
    return {"attempted": attempted}


def _directory_units(all_users: list[dict]) -> dict[str, str] | None:
    from app.switches import switch_value

    if switch_value("activity_leaderboard_teams") != "directory" or not directory_enabled():
        return None
    try:
        return unit_for(all_users)
    except RequiresPostgresBackend:
        return None


def _directory_teams(all_users: list[dict], unit_by_user: dict[str, str]) -> list[tuple[str, list[str]]]:
    teams: dict[str, list[str]] = {}
    for u in all_users:
        teams.setdefault(unit_by_user.get(u["id"]) or NOT_IN_DIRECTORY, []).append(u["id"])
    named = sorted((name, ids) for name, ids in teams.items() if name != NOT_IN_DIRECTORY)
    if NOT_IN_DIRECTORY in teams:
        named.append((NOT_IN_DIRECTORY, teams[NOT_IN_DIRECTORY]))
    return named


def _group_teams(
    groups: list[dict], members_by_group: dict[str, list[str]], all_users: list[dict]
) -> list[tuple[str, list[str]]]:
    teams = [(g["name"], ids) for g in groups if (ids := members_by_group.get(g["id"]))]
    grouped_user_ids = {uid for _, ids in teams for uid in ids}
    no_team_ids = [u["id"] for u in all_users if u["id"] not in grouped_user_ids]
    if no_team_ids:
        teams.append(("No team", no_team_ids))
    return teams


def pooled_small_teams(teams: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    kept: list[tuple[str, list[str]]] = []
    small: list[str] = []
    for name, member_ids in teams:
        if name == OTHER_TEAM or len(member_ids) < _TEAM_MIN_MEMBERS:
            small.extend(member_ids)
        else:
            kept.append((name, member_ids))
    counted = {uid for _, member_ids in kept for uid in member_ids}
    pooled = [uid for uid in dict.fromkeys(small) if uid not in counted]
    if len(pooled) >= _TEAM_MIN_MEMBERS:
        kept.append((OTHER_TEAM, pooled))
    return kept


def leaderboard_teams(all_users: list[dict]) -> tuple[list[tuple[str, list[str]]], str]:
    unit_by_user = _directory_units(all_users)
    if unit_by_user is not None:
        return _directory_teams(all_users, unit_by_user), NOT_IN_DIRECTORY
    groups = [g for g in user_groups_repo().list_all() if not g.get("is_system")]
    members_by_group = user_group_members_repo().list_active_member_ids_by_group(
        [g["id"] for g in groups], active_only=False
    )
    return _group_teams(groups, members_by_group, all_users), "No team"


def team_names_by_user(teams: list[tuple[str, list[str]]]) -> dict[str, list[str]]:
    names: dict[str, list[str]] = {}
    for name, member_ids in teams:
        for uid in member_ids:
            names.setdefault(uid, []).append(name)
    return names


def build_activity_leaderboard(
    current_user_id: str, period_days: int, seat: Callable[[], dict[str, dict] | None] | None = None
) -> dict | None:
    with ensure_request_memo():
        return _build_activity_leaderboard(current_user_id, period_days, seat)


def _with_seat_usage(rows: list[dict], all_users: list[dict], seat: dict[str, dict] | None) -> list[dict]:
    if not seat:
        return rows
    user_id_by_email = {str(u["email"]).lower(): u["id"] for u in all_users if u.get("email")}
    merged = {r["user_id"]: {**r, "seat_tokens": 0, "enterprise": False} for r in rows}
    for email, usage in seat.items():
        user_id = user_id_by_email.get(email)
        if user_id is None or (user_id not in merged and not usage["tokens"]):
            continue
        row = merged.setdefault(
            user_id, {"user_id": user_id, "tokens": 0, "prompts": 0, "active_days": 0, "seat_tokens": 0}
        )
        row.update(
            {
                "tokens": row["tokens"] + usage["tokens"],
                "seat_tokens": usage["tokens"],
                "active_days": max(row["active_days"], usage["days"]),
                "enterprise": True,
            }
        )
    return list(merged.values())


def _build_activity_leaderboard(
    current_user_id: str, period_days: int, seat: Callable[[], dict[str, dict] | None] | None = None
) -> dict | None:
    from app.switches import switch_value

    if not switch_value("activity_leaderboard"):
        return None

    since = period_start(period_days)
    try:
        rows = _cached_value(
            _leaderboard_rows_key(period_days), since, lambda: usage_repo().summary_active_days_by_user(since)
        )
        all_users = users_repo().list_all()
        teams, no_team = leaderboard_teams(all_users)
    except Exception:
        logger.warning("could not build the activity leaderboard", exc_info=True)
        return {"state": "unavailable", "rows": [], "teams": []}

    try:
        rows = _with_seat_usage(rows, all_users, seat() if seat else None)
    except Exception:
        logger.warning("could not add Claude Enterprise seat usage to the leaderboard", exc_info=True)

    if not rows:
        return {"state": "empty", "rows": [], "teams": []}

    info_by_id = {u["id"]: {"email": u.get("email"), "name": u.get("name")} for u in all_users}
    activity_by_user = {r["user_id"]: r for r in rows}
    teams_for_user = team_names_by_user(teams)

    ranked_all = ranked(rows)
    top = [r for r in ranked_all if r["rank"] <= _LEADERBOARD_TOP_N]
    top_ids = {r["user_id"] for r in top}

    def _row_payload(r: dict) -> dict:
        info = info_by_id.get(r["user_id"])
        return {
            "rank": r["rank"],
            "user_id": r["user_id"],
            "display_name": _display_name(info, r["user_id"]),
            "team_label": ", ".join(team_display(name)[0] for name in teams_for_user.get(r["user_id"], [])) or no_team,
            "tokens": r["tokens"],
            "prompts": r["prompts"],
            "active_days": r["active_days"],
            "is_me": r["user_id"] == current_user_id,
            "enterprise": bool(r.get("enterprise")),
            "seat_tokens": r.get("seat_tokens"),
        }

    leaderboard_rows = [_row_payload(r) for r in top]
    if current_user_id not in top_ids and current_user_id in activity_by_user:
        mine = next(r for r in ranked_all if r["user_id"] == current_user_id)
        leaderboard_rows.append(_row_payload(mine))

    team_rollup = [_team_stats(name, member_ids, activity_by_user) for name, member_ids in pooled_small_teams(teams)]

    return {
        "state": "ready",
        "rows": leaderboard_rows,
        # How many people the top ranks hold. Ties share a rank, so "the top
        # 10" can be more than ten people — the heading says so rather than
        # promising ten rows and drawing fourteen.
        "top_count": len(top),
        "teams": team_rollup,
        "with_seat": any(r.get("enterprise") for r in rows),
    }


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


def _curated_authors(plugins: list[dict], marketplace_names: dict[str, str]) -> dict[str, str]:
    labels: dict[str, set[str]] = {}
    for plugin in plugins:
        label = (plugin.get("author_name") or "").strip() or marketplace_names.get(plugin["marketplace_id"], "")
        labels.setdefault(plugin["name"], set()).add(label.strip())
    return {name: next(iter(found)) for name, found in labels.items() if len(found) == 1 and "" not in found}


def _store_synthetic(row: dict) -> str | None:
    if row.get("source") != "flea":
        return None
    return row.get("ref_id") or str(row["skill_name"]).split(":", 1)[-1]


def _skill_author(row: dict, store_by_synthetic: dict[str, dict], curated: dict[str, str], person) -> str:
    source, ref_id = row.get("source"), row.get("ref_id")
    if source == "curated" and ref_id:
        return curated.get(ref_id, UNKNOWN_AUTHOR)
    entity = store_by_synthetic.get(_store_synthetic(row) or "")
    if entity:
        return person(entity["owner_user_id"], entity["owner_username"])
    return UNKNOWN_AUTHOR


def _published(version: dict, published_submissions: set[str], version_no: int) -> bool:
    submission_id = version.get("submission_id")
    if submission_id:
        return submission_id in published_submissions
    return int(version.get("n") or 0) <= version_no


def _contributions(since: datetime, entities: list[dict], person) -> list[tuple[datetime, str, str, str]]:
    events: list[tuple[datetime, str, str, str]] = []
    for entity in entities:
        if entity.get("visibility_status") != "approved":
            continue
        owner = entity["owner_user_id"]
        created = _aware(entity.get("created_at"))
        if created and created >= since:
            events.append((created, owner, person(owner, entity["owner_username"]), "new"))
        published_submissions = set(entity.get("published_submission_ids") or [])
        version_no = int(entity.get("version_no") or 0)
        for version in entity.get("version_history") or []:
            try:
                is_update = int(version.get("n") or 0) >= 2
            except (TypeError, ValueError):
                continue
            uploaded = _aware(version.get("created_at"))
            if not is_update or uploaded is None or uploaded < since:
                continue
            if not _published(version, published_submissions, version_no):
                continue
            uploader = version.get("created_by") or owner
            fallback = entity["owner_username"] if uploader == owner else ""
            events.append((uploaded, uploader, person(uploader, fallback), "updates"))
    return events


def _plugin_contributions(since: datetime) -> list[tuple[datetime, str, str, str]]:
    try:
        facts = marketplace_contributions_repo().list_since(since)
    except RequiresPostgresBackend:
        return []
    events: list[tuple[datetime, str, str, str]] = []
    for fact in facts:
        label = (fact.get("author_name") or "").strip() or fact["marketplace_name"]
        events.append((fact["occurred_at"], f"plugin-author:{label}", label, fact["kind"]))
    return events


def build_activity_skills(period_days: int) -> dict | None:
    from app.switches import switch_value

    if not switch_value("activity_leaderboard") or not switch_value("activity_skills"):
        return None

    since = period_start(period_days)
    try:
        return _cached_value(_skills_key(period_days), since, lambda: _compute_activity_skills(since))
    except Exception:
        logger.warning("could not build the activity skills section", exc_info=True)
        return {"state": "unavailable", "top_skills": [], "weeks": [], "contributors": []}


def _compute_activity_skills(since: datetime) -> dict:
    top = usage_repo().activity_top_skills(since, limit=_SKILLS_TOP_N, min_users=_SKILLS_MIN_USERS)
    synthetic_names = sorted({name for name in map(_store_synthetic, top) if name})
    entities = store_entities_repo().list_contribution_facts(since, synthetic_names)
    plugins = marketplace_plugins_repo().list_all()
    registries = marketplace_registry_repo().list_all()
    plugin_events = _plugin_contributions(since)
    user_ids = {e["owner_user_id"] for e in entities} | {
        v["created_by"] for e in entities for v in e.get("version_history") or [] if v.get("created_by")
    }
    info_by_id = users_repo().get_info_by_ids(sorted(user_ids))

    def person(user_id: str, fallback: str) -> str:
        info = info_by_id.get(user_id)
        if info is None and fallback:
            return fallback
        return _display_name(info, fallback or user_id)

    store_by_synthetic = {e["synthetic_name"]: e for e in entities if e.get("synthetic_name")}
    for e in entities:
        if e.get("visibility_status") == "archived" and e.get("name"):
            store_by_synthetic.setdefault(suffixed_name(strip_archive_suffix(e["name"]), e["owner_username"]), e)
    curated = _curated_authors(plugins, {r["id"]: r.get("name") or "" for r in registries})
    top_skills = [
        {
            "skill": row["skill_name"],
            "author": _skill_author(row, store_by_synthetic, curated, person),
            "invocations": row["invocations"],
            "users": row["distinct_users"],
        }
        for row in top
    ]

    events = _contributions(since, entities, person) + plugin_events
    today = datetime.now(UTC).date()
    week = since.date() - timedelta(days=since.date().weekday())
    weeks: dict[date, dict[str, Any]] = {}
    while week <= today:
        weeks[week] = {
            "week_start": week.isoformat(),
            "label": f"{week.day} {week.strftime('%b')}",
            "new": 0,
            "updates": 0,
        }
        week += timedelta(days=7)
    contributors: dict[str, dict[str, Any]] = {}
    for moment, key, label, kind in events:
        day = moment.astimezone(UTC).date()
        bucket = weeks.get(day - timedelta(days=day.weekday()))
        if bucket is not None:
            bucket[kind] += 1
        row = contributors.setdefault(key, {"author": label, "new": 0, "updates": 0})
        row[kind] += 1

    if not top_skills and not events:
        return {"state": "empty", "top_skills": [], "weeks": list(weeks.values()), "contributors": []}
    ranked = sorted(contributors.values(), key=lambda r: (-(r["new"] + r["updates"]), -r["new"], r["author"]))
    return {
        "state": "ready",
        "top_skills": top_skills,
        "weeks": list(weeks.values()),
        "contributors": ranked[:_CONTRIBUTORS_TOP_N],
    }


def last_session_upload_at(user_id: str) -> Any:
    try:
        rows, _ = audit_repo().query(user_id=user_id, action="session.upload", limit=1)
    except Exception:
        logger.debug("could not read last session.upload for %s", user_id, exc_info=True)
        return None
    return rows[0].get("timestamp") if rows else None


def record_leaderboard_view(
    user_id: str, period_days: int, leaderboard: dict | None, skills: dict | None = None
) -> None:
    leaderboard_ready = bool(leaderboard) and leaderboard.get("state") == "ready"
    skills_ready = bool(skills) and skills.get("state") == "ready"
    if not leaderboard_ready and not skills_ready:
        return
    from src.audit_helpers import log_safe

    log_safe(
        user_id=str(user_id),
        action="usage.leaderboard_view",
        resource="activity_leaderboard",
        params={
            "days": period_days,
            "people": len(leaderboard.get("rows") or []) if leaderboard_ready else 0,
            "skill_contributors": len(skills.get("contributors") or []) if skills_ready else 0,
        },
        result="success",
    )
