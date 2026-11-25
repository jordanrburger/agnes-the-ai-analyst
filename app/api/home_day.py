from __future__ import annotations

import html
import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.home_layout import _require_home_dashboard
from app.api.v2_cache import TTLCache
from app.auth.dependencies import get_current_user, require_person_credential

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/me/home",
    tags=["me-home"],
    dependencies=[Depends(_require_home_dashboard), Depends(require_person_credential)],
)

DayKind = Literal["meetings", "tasks"]

SLUG: dict[str, str] = {"meetings": "google-calendar", "tasks": "linear"}
TOOL: dict[str, str] = {"meetings": "list_events", "tasks": "list_issues"}
SOURCE_NAME: dict[str, str] = {"meetings": "Google Calendar", "tasks": "Linear"}

MAX_ITEMS = 25
MAX_PAGES = 4
OPEN_ISSUE_TYPES = {"triage", "backlog", "unstarted", "started"}
SKIPPED_EVENT_TYPES = {"workinglocation", "birthday", "outofoffice"}

CALENDAR_URL = "https://calendar.google.com/calendar/r/day"
LINEAR_HOME = "https://linear.app"
FALLBACK_URL: dict[str, str] = {"meetings": CALENDAR_URL, "tasks": LINEAR_HOME}
LINEAR_URL = re.compile(r"^(https://linear\.app/[^/]+)/")
LINE_BREAK = re.compile(r"<(?:br|/?p|/?div|/?li)\b[^>]*>", re.IGNORECASE)
TAG = re.compile(
    r"</?(?:a|b|i|u|em|strong|span|font|ul|ol|li|p|div|br|h[1-6]|code|pre|blockquote)\b[^>]*>", re.IGNORECASE
)

DESCRIPTION_MAX = 1500
ATTENDEES_MAX = 20

_cache = TTLCache(maxsize=2048, ttl_seconds=120)


class DayFeedItem(BaseModel):
    id: str
    title: str
    url: str | None = None
    start: str | None = Field(default=None, description="Meeting start, ISO 8601 with offset.")
    end: str | None = None
    all_day: bool = False
    join_url: str | None = None
    context: str | None = None
    organizer: str | None = None
    location: str | None = None
    attendees: list[str] = Field(default=[], description="The other people invited, by name or email.")
    description: str | None = Field(default=None, description="The agenda or issue text, plain, clipped.")
    status: Literal["todo", "in_progress", "blocked"] | None = None
    status_name: str | None = None
    stage: Literal["backlog", "triage", "todo", "in_progress", "in_review", "blocked"] | None = Field(
        default=None,
        description="Where an issue stands: in_review is a started status named like review, QA or verify; backlog issues come last, listed for meeting matching.",
    )
    priority: int | None = Field(default=None, description="Linear priority: 1 urgent, 2 high, 3 medium, 4 low.")
    updated_at: str | None = None
    labels: list[str] = []
    due: str | None = None
    project: str | None = None


class DayFeed(BaseModel):
    state: Literal["ready", "not_connected", "expired", "unavailable", "error"] = Field(
        description=(
            "ready: items are the caller's; not_connected / expired: sign in first; "
            "unavailable: the connection has no readable list tool for the caller; "
            "error: the upstream call failed (message says so)."
        )
    )
    items: list[DayFeedItem] = []
    message: str | None = None
    more_url: str | None = Field(default=None, description="Where the full calendar or issue list lives.")
    backlog_count: int | None = Field(default=None, description="Assigned issues in Backlog: counted, not listed.")


SignIn = Literal["connected", "not_connected", "expired"]


def _source_for(user: dict, kind: str) -> tuple[dict | None, SignIn]:
    from app.services.connection_popularity import source_catalog_entry
    from app.services.per_user_connections import connection_state_by_source
    from src.repositories import mcp_sources_repo

    states = connection_state_by_source(user)
    best: tuple[dict | None, SignIn] = (None, "not_connected")
    for source in mcp_sources_repo().list_all(enabled_only=True):
        if source.get("scope") != "per_user" or source["id"] not in states:
            continue
        if (source_catalog_entry(source) or {}).get("slug") != SLUG[kind]:
            continue
        state = states[source["id"]]
        if state == "connected":
            return source, "connected"
        if state == "expired" or best[0] is None:
            best = (source, "expired" if state == "expired" else "not_connected")
    return best


def _tool_for(source: dict, kind: str) -> dict | None:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    return next(
        (
            t
            for t in tool_registry_repo().list_for_source(source["id"])
            if t.get("original_name") == TOOL[kind] and t.get("mode") == PASSTHROUGH and t.get("enabled", True)
        ),
        None,
    )


def _zone(tz: str | None) -> ZoneInfo | None:
    if not tz:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"error": "unknown_time_zone"}) from exc


def _today(zone: ZoneInfo | None) -> date:
    return datetime.now(zone or UTC).date()


def _arguments(kind: str, zone: ZoneInfo | None) -> dict[str, Any]:
    if kind == "tasks":
        return {
            "assignee": "me",
            "limit": 250,
            "orderBy": "updatedAt",
            "fields": [
                "id",
                "title",
                "description",
                "url",
                "status",
                "statusType",
                "priority",
                "dueDate",
                "project",
                "team",
                "labels",
                "updatedAt",
            ],
        }
    zone = zone or ZoneInfo("UTC")
    day = _today(zone)
    args: dict[str, Any] = {
        "startTime": f"{day.isoformat()}T00:00:00",
        "endTime": f"{(day + timedelta(days=1)).isoformat()}T00:00:00",
        "orderBy": "startTime",
        "pageSize": 50,
        "timeZone": zone.key,
    }
    return args


def _rows(data: Any, key: str) -> list[dict]:
    if isinstance(data, dict):
        data = data.get(key, data.get("items", data.get("nodes")))
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _web(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _local_midnight(day: Any, zone: ZoneInfo | None) -> str | None:
    try:
        return datetime.combine(date.fromisoformat(str(day)), time(), zone or UTC).isoformat()
    except ValueError:
        return None


def _instant(stamp: str | None) -> float:
    try:
        return datetime.fromisoformat(stamp).timestamp() if stamp else float("inf")
    except ValueError:
        return float("inf")


def _text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("displayName") or value.get("title")
    return str(value).strip() or None if isinstance(value, str | int) else None


def _plain(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = html.unescape(TAG.sub("", LINE_BREAK.sub("\n", value)))
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:DESCRIPTION_MAX] or None


def _person(attendee: dict) -> str | None:
    return _text(attendee.get("displayName")) or _text(attendee.get("email"))


def parse_meetings(data: Any, zone: ZoneInfo | None = None) -> list[DayFeedItem]:
    items: list[DayFeedItem] = []
    for event in _rows(data, "events"):
        kind = str(event.get("eventType") or "").replace("_", "").lower()
        if event.get("status") == "cancelled" or kind in SKIPPED_EVENT_TYPES:
            continue
        attendees = [a for a in event.get("attendees") or [] if isinstance(a, dict)]
        me = next((a for a in attendees if a.get("self")), None)
        if me and me.get("responseStatus") == "declined":
            continue
        start, end = event.get("start") or {}, event.get("end") or {}
        all_day = "dateTime" not in start and "date" in start
        others = [a for a in attendees if not a.get("self") and not a.get("resource")]
        organizer = event.get("organizer") or {}
        organizer_name = None if organizer.get("self") else _text(organizer)
        context = " · ".join(
            part
            for part in (
                f"{len(others) + 1} people" if len(others) > 1 else None,
                organizer_name,
                _text(event.get("location")),
            )
            if part
        )
        conference = event.get("conferenceData") or {}
        join = _web(event.get("conferenceUrl")) or _web(event.get("hangoutLink"))
        join = join or _web((conference.get("videoEntryPoint") or {}).get("uri"))
        join = join or next(
            (
                _web(p.get("uri"))
                for p in conference.get("entryPoints") or []
                if isinstance(p, dict) and p.get("entryPointType") == "video"
            ),
            None,
        )
        items.append(
            DayFeedItem(
                id=str(event.get("id") or len(items)),
                title=_text(event.get("summary")) or "Busy",
                url=_web(event.get("htmlLink")),
                start=_local_midnight(start.get("date"), zone) if all_day else start.get("dateTime"),
                end=_local_midnight(end.get("date"), zone) if all_day else end.get("dateTime"),
                all_day=all_day,
                join_url=None if all_day else join,
                context=context or None,
                organizer=organizer_name,
                location=_text(event.get("location")),
                attendees=[p for a in others[:ATTENDEES_MAX] if (p := _person(a))],
                description=_plain(event.get("description")),
            )
        )
    items.sort(key=lambda i: (not i.all_day, _instant(i.start)))
    return items[:MAX_ITEMS]


def _priority(issue: dict) -> int:
    value = issue.get("priority")
    if isinstance(value, dict):
        value = value.get("value")
    return value if isinstance(value, int) and value > 0 else 5


def _status_type(issue: dict) -> str:
    status = issue.get("status")
    raw = issue.get("statusType") or (status.get("type") if isinstance(status, dict) else None)
    return str(raw or "").lower()


def _labels(issue: dict) -> list[str]:
    raw = issue.get("labels")
    if isinstance(raw, dict):
        raw = raw.get("nodes")
    return [name for label in raw if (name := _text(label))] if isinstance(raw, list) else []


def _status_name(issue: dict) -> str | None:
    return _text(issue.get("status"))


def _task_status(issue: dict, labels: list[str]) -> Literal["todo", "in_progress", "blocked"]:
    if any(name.strip().lower() == "blocked" for name in [_status_name(issue) or "", *labels]):
        return "blocked"
    return "in_progress" if _status_type(issue) == "started" else "todo"


Stage = Literal["backlog", "triage", "todo", "in_progress", "in_review", "blocked"]

REVIEW_WORDS = ("review", "qa", "verif")

STAGE_ORDER: dict[str, int] = {"blocked": 0, "in_progress": 1, "triage": 2, "todo": 2, "in_review": 3, "backlog": 4}


def _stage(issue: dict, labels: list[str]) -> Stage:
    kind = _status_type(issue)
    if kind == "backlog":
        return "backlog"
    if _task_status(issue, labels) == "blocked":
        return "blocked"
    if kind == "started":
        name = (_status_name(issue) or "").lower()
        return "in_review" if any(word in name for word in REVIEW_WORDS) else "in_progress"
    return "triage" if kind == "triage" else "todo"


def _open(issue: dict) -> bool:
    return _status_type(issue) in OPEN_ISSUE_TYPES or not _status_type(issue)


def backlog_count(data: Any) -> int:
    return sum(1 for i in _rows(data, "issues") if _status_type(i) == "backlog")


def parse_issues(data: Any) -> list[DayFeedItem]:
    issues = [(i, _labels(i)) for i in _rows(data, "issues") if _open(i)]
    issues.sort(
        key=lambda pair: (
            _stage(*pair) != "blocked",
            pair[0].get("dueDate") is None,
            pair[0].get("dueDate") or "",
            STAGE_ORDER[_stage(*pair)],
            _priority(pair[0]),
        )
    )
    groups: dict[str, list[tuple[dict, list[str]]]] = {"move": [], "in_review": [], "backlog": []}
    for pair in issues:
        stage = _stage(*pair)
        groups[stage if stage in groups else "move"].append(pair)
    items = []
    for issue, labels in [pair for group in groups.values() for pair in group[:MAX_ITEMS]]:
        ref = str(issue.get("id") or "")
        items.append(
            DayFeedItem(
                id=ref,
                title=_text(issue.get("title")) or ref,
                url=_web(issue.get("url")),
                status=_task_status(issue, labels),
                status_name=_status_name(issue),
                stage=_stage(issue, labels),
                priority=_priority(issue) if _priority(issue) < 5 else None,
                updated_at=_text(issue.get("updatedAt")),
                labels=labels,
                description=_plain(issue.get("description")),
                due=issue.get("dueDate"),
                project=_text(issue.get("project")) or _text(issue.get("team")),
                context=ref or None,
            )
        )
    return items


def linear_my_issues(items: list[DayFeedItem]) -> str:
    workspace = next((m.group(1) for i in items if i.url and (m := LINEAR_URL.match(i.url))), None)
    return f"{workspace}/my-issues/assigned" if workspace else LINEAR_HOME


class _Target(NamedTuple):
    source: dict
    tool: dict


def _may_use(tool: dict, user: dict) -> bool:
    from app.api.mcp_policy import user_may_use_tool
    from app.auth.elevation import admin_reach

    return admin_reach(user) or user_may_use_tool(tool, user["id"])


def _target(user: dict, kind: str) -> _Target | DayFeed:
    source, state = _source_for(user, kind)
    if source is None or state != "connected":
        return DayFeed(state="expired" if state == "expired" else "not_connected")
    tool = _tool_for(source, kind)
    if tool is None or not _may_use(tool, user):
        return DayFeed(state="unavailable", more_url=FALLBACK_URL[kind])
    return _Target(source, tool)


def _failed(kind: str) -> DayFeed:
    return DayFeed(
        state="error", message=f"{SOURCE_NAME[kind]} couldn’t be read right now.", more_url=FALLBACK_URL[kind]
    )


def _readable(data: Any, key: str) -> bool:
    return isinstance(data, list) or (isinstance(data, dict) and any(k in data for k in (key, "items", "nodes")))


def _next_cursor(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    page = data.get("pageInfo")
    info: dict = page if isinstance(page, dict) else data
    more = info.get("hasNextPage")
    cursor = info.get("endCursor") or info.get("cursor")
    return str(cursor) if more and cursor else None


async def _read(kind: str, request: Request, user: dict, zone: ZoneInfo | None, target: _Target) -> DayFeed:
    from app.api.mcp_passthrough import InvokeRequest, invoke_passthrough_tool

    key = "events" if kind == "meetings" else "issues"
    arguments = _arguments(kind, zone)
    rows: list[dict] = []
    for _page in range(MAX_PAGES if kind == "tasks" else 1):
        try:
            result = await invoke_passthrough_tool(
                target.tool["tool_id"], InvokeRequest(arguments=arguments), request, user
            )
        except HTTPException as exc:
            if exc.status_code == 403:
                return DayFeed(state="expired")
            if exc.status_code == 404:
                return DayFeed(state="unavailable", more_url=FALLBACK_URL[kind])
            logger.info("home %s read failed with %s", kind, exc.status_code)
            return _failed(kind)
        if result.is_error or not _readable(result.data, key):
            logger.info("home %s read returned an error or an unreadable answer", kind)
            return _failed(kind)
        rows.extend(_rows(result.data, key))
        cursor = _next_cursor(result.data)
        if cursor is None:
            break
        arguments = {**arguments, "cursor": cursor}
    if kind == "meetings":
        return DayFeed(state="ready", items=parse_meetings(rows, zone), more_url=CALENDAR_URL)
    items = parse_issues(rows)
    return DayFeed(state="ready", items=items, more_url=linear_my_issues(items), backlog_count=backlog_count(rows))


@router.get("/day/{kind}", response_model=DayFeed)
async def get_day(
    kind: DayKind,
    request: Request,
    tz: str | None = Query(default=None, description="The viewer's IANA time zone; sets what “today” means."),
    fresh: bool = Query(default=False, description="Skip the two-minute cache."),
    user: dict = Depends(get_current_user),
) -> DayFeed:
    """Today's meetings (Google Calendar) or the caller's open assigned issues
    (Linear), read through the caller's own connection with the same grant,
    sign-in and rate-limit gates as any passthrough tool call."""
    return await day_feed(kind, request, user, _zone(tz), fresh)


async def day_feed(kind: str, request: Request, user: dict, zone: ZoneInfo | None, fresh: bool = False) -> DayFeed:
    target = await run_in_threadpool(_target, user, kind)
    key = f"{user['id']}|{kind}|{zone.key if zone else ''}|{_today(zone).isoformat()}"
    if isinstance(target, DayFeed):
        _cache.invalidate(key)
        return target
    if not fresh:
        cached = _cache.get(key)
        if cached is not None:
            return cached
    feed = await _read(kind, request, user, zone, target)
    if feed.state == "ready":
        _cache.set(key, feed)
    else:
        _cache.invalidate(key)
    return feed


ISSUE_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,9}-\d{1,7}$")
LINEAR_TAG = re.compile(
    r"</?(?:pull-request|issue|user|document|project|mention|cycle|team|initiative|milestone)\b[^>\n]*>"
)
COMMENTS_SHOWN = 3
COMMENT_MAX = 600
ISSUE_TEXT_MAX = 6000


class LinearIssueRef(BaseModel):
    key: str
    title: str | None = None
    status: str | None = None
    url: str | None = None


class LinearIssueLink(BaseModel):
    title: str
    url: str


class LinearIssueComment(BaseModel):
    author: str | None = None
    body: str
    created_at: str | None = None


class LinearIssueDetail(BaseModel):
    state: Literal["ready", "not_connected", "expired", "unavailable", "error"]
    description: str | None = Field(default=None, description="Markdown with Linear's own tags removed, clipped.")
    status_since: str | None = Field(default=None, description="When the issue entered its current status.")
    parent: LinearIssueRef | None = None
    blocked_by: list[LinearIssueRef] = []
    links: list[LinearIssueLink] = Field(default=[], description="Pull requests and other attachments on the issue.")
    comments: list[LinearIssueComment] = Field(default=[], description="The newest comments first.")
    comment_count: int | None = Field(default=None, description="None when comments couldn't be read.")
    more_comments: bool = Field(default=False, description="Linear holds more comments than were counted.")


_issue_cache = TTLCache(maxsize=1024, ttl_seconds=120)


def _markdown(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"\n{3,}", "\n\n", LINEAR_TAG.sub("", value)).strip()
    return (text[:limit].rstrip() + "…" if len(text) > limit else text) or None


def _issue_url(key: str, sibling: str | None) -> str | None:
    match = LINEAR_URL.match(sibling or "")
    return f"{match.group(1)}/issue/{key}" if match else None


def _ref(value: Any, sibling: str | None) -> LinearIssueRef | None:
    if isinstance(value, str):
        return LinearIssueRef(key=value, url=_issue_url(value, sibling)) if ISSUE_KEY.fullmatch(value) else None
    if not isinstance(value, dict):
        return None
    key = _text(value.get("identifier")) or _text(value.get("id"))
    if not key or not ISSUE_KEY.fullmatch(key):
        return None
    return LinearIssueRef(
        key=key,
        title=_text(value.get("title")),
        status=_text(value.get("status")) or _text(value.get("state")),
        url=_web(value.get("url")) or _issue_url(key, sibling),
    )


def _status_since(issue: dict) -> str | None:
    history = [h for h in issue.get("stateHistory") or [] if isinstance(h, dict)]
    current = next((h for h in reversed(history) if not h.get("endedAt")), None)
    return _text(current.get("startedAt")) if current else None


def parse_issue_detail(issue: Any, comments: Any) -> LinearIssueDetail:
    data = issue if isinstance(issue, dict) else {}
    url = _web(data.get("url"))
    relations = data.get("relations") if isinstance(data.get("relations"), dict) else {}
    links = [
        LinearIssueLink(title=title, url=link)
        for a in data.get("attachments") or []
        if isinstance(a, dict) and (title := _text(a.get("title"))) and (link := _web(a.get("url")))
    ]
    rows = sorted(
        (c for c in _rows(comments, "comments") if isinstance(c.get("body"), str) and c["body"].strip()),
        key=lambda c: str(c.get("createdAt") or ""),
        reverse=True,
    )
    return LinearIssueDetail(
        state="ready",
        description=_markdown(data.get("description"), ISSUE_TEXT_MAX),
        status_since=_status_since(data),
        parent=_ref(data.get("parentId") or data.get("parent"), url),
        blocked_by=[r for v in relations.get("blockedBy") or [] if (r := _ref(v, url))],
        links=links,
        comments=[
            LinearIssueComment(
                author=_text(c.get("author")),
                body=_markdown(c.get("body"), COMMENT_MAX) or "",
                created_at=_text(c.get("createdAt")),
            )
            for c in rows[:COMMENTS_SHOWN]
        ],
        comment_count=len(rows) if comments is not None else None,
        more_comments=_next_cursor(comments) is not None,
    )


def _named_tool(source: dict, name: str, user: dict) -> dict | None:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    tool = next(
        (
            t
            for t in tool_registry_repo().list_for_source(source["id"])
            if t.get("original_name") == name and t.get("mode") == PASSTHROUGH and t.get("enabled", True)
        ),
        None,
    )
    if tool is None or not _may_use(tool, user):
        return None
    return tool


async def _issue_call(tool: dict, arguments: dict, request: Request, user: dict) -> Any:
    from app.api.mcp_passthrough import InvokeRequest, invoke_passthrough_tool

    result = await invoke_passthrough_tool(tool["tool_id"], InvokeRequest(arguments=arguments), request, user)
    return None if result.is_error else result.data


async def read_issue(key: str, request: Request, user: dict) -> LinearIssueDetail:
    target = await run_in_threadpool(_target, user, "tasks")
    if isinstance(target, DayFeed):
        return LinearIssueDetail(state="unavailable" if target.state == "unavailable" else target.state)
    get_tool = await run_in_threadpool(_named_tool, target.source, "get_issue", user)
    if get_tool is None:
        return LinearIssueDetail(state="unavailable")
    comment_tool = await run_in_threadpool(_named_tool, target.source, "list_comments", user)
    try:
        issue = await _issue_call(get_tool, {"id": key, "includeRelations": True}, request, user)
    except HTTPException as exc:
        if exc.status_code == 403:
            return LinearIssueDetail(state="expired")
        logger.info("home issue read failed with %s", exc.status_code)
        return LinearIssueDetail(state="error")
    if not isinstance(issue, dict):
        logger.info("home issue read returned an error or an unreadable answer")
        return LinearIssueDetail(state="error")
    comments = None
    if comment_tool is not None:
        try:
            comments = await _issue_call(
                comment_tool, {"issueId": key, "limit": 250, "orderBy": "createdAt"}, request, user
            )
        except HTTPException as exc:
            logger.info("home issue comments read failed with %s", exc.status_code)
    return parse_issue_detail(issue, comments)


@router.get("/day/tasks/{key}", response_model=LinearIssueDetail)
async def get_issue_detail(
    key: str,
    request: Request,
    fresh: bool = Query(default=False, description="Skip the two-minute cache."),
    user: dict = Depends(get_current_user),
) -> LinearIssueDetail:
    """One of the caller's Linear issues in depth: description, how long it has
    sat in its status, parent, blockers, linked pull requests and the newest
    comments, read through the caller's own Linear connection."""
    if not ISSUE_KEY.fullmatch(key):
        raise HTTPException(status_code=422, detail={"error": "invalid_issue_key"})
    cache_key = f"{user['id']}|{key.upper()}"
    target = await run_in_threadpool(_target, user, "tasks")
    if isinstance(target, DayFeed):
        _issue_cache.invalidate(cache_key)
        return LinearIssueDetail(state=target.state)
    if await run_in_threadpool(_named_tool, target.source, "get_issue", user) is None:
        _issue_cache.invalidate(cache_key)
        return LinearIssueDetail(state="unavailable")
    if not fresh and (cached := _issue_cache.get(cache_key)) is not None:
        return cached
    detail = await read_issue(key.upper(), request, user)
    if detail.state == "ready":
        _issue_cache.set(cache_key, detail)
    return detail
