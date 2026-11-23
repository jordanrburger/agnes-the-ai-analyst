from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from app.auth.access import require_admin
from app.auth.super_admin import require_transcript_access
from app.cursor import MAX_OFFSET
from app.instance_config import get_value
from src.audit_helpers import log_safe
from src.repositories import session_analysis_snapshots_repo, session_facets_repo, session_taxonomy_repo
from src.session_analysis import history
from src.session_analysis.history import TrendRange

router = APIRouter(prefix="/api/admin/session-analysis", tags=["admin-session-analysis"])

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RANGE = Query(
    default="4w",
    description="4w: the last four weeks. 3m: the last 13 weeks. launch: since the launch date "
    "(`session_analysis.launch_date`, else the first analysed conversation). all: since the first analysed conversation.",
)


class SessionAnalysisHistoryLaunch(BaseModel):
    date: date | None
    source: Literal["admin_set", "first_conversation"] | None


class SessionAnalysisHistoryWeek(BaseModel):
    since: datetime
    until: datetime
    conversations: int
    people: int
    succeeded: int
    success_rate: float | None
    small_sample: bool = Field(description="Fewer conversations than `min_rate_count`: read the rate as noise.")


class SessionAnalysisHistoryTotals(BaseModel):
    conversations: int
    people: int
    succeeded: int
    success_rate: float | None
    small_sample: bool


class SessionAnalysisHistory(BaseModel):
    range: TrendRange
    since: datetime
    until: datetime
    launch: SessionAnalysisHistoryLaunch
    min_rate_count: int
    weeks: list[SessionAnalysisHistoryWeek]
    totals: SessionAnalysisHistoryTotals


class SessionAnalysisSnapshotCounts(BaseModel):
    conversations: int
    people: int
    succeeded: int
    success_rate: float | None
    small_sample: bool


class SessionAnalysisSnapshotTheme(SessionAnalysisSnapshotCounts):
    theme_id: str
    name: str | None
    recent: SessionAnalysisSnapshotCounts


class SessionAnalysisSnapshotPayload(BaseModel):
    version: int
    min_rate_count: int
    launch: SessionAnalysisHistoryLaunch
    since: datetime | None
    as_of: datetime
    recent_since: datetime
    adoption: SessionAnalysisSnapshotCounts
    recent: SessionAnalysisSnapshotCounts
    themes: list[SessionAnalysisSnapshotTheme]


class SessionAnalysisSnapshotSummary(BaseModel):
    id: str
    label: str | None
    taken_at: datetime
    as_of: datetime
    since: datetime | None
    backdated: bool = Field(
        description="Taken after `as_of`: its Themes are the ones that existed on `taken_at`, not on `as_of`."
    )


class SessionAnalysisSnapshot(SessionAnalysisSnapshotSummary):
    payload: SessionAnalysisSnapshotPayload


class SessionAnalysisSnapshotList(BaseModel):
    snapshots: list[SessionAnalysisSnapshotSummary]
    next_offset: int | None = Field(description="Pass as `offset` for the next page; null on the last page.")


class SessionAnalysisSnapshotCreate(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    as_of: date | None = Field(
        default=None,
        description="Count conversations up to the end of this day; empty is now. A past day back-dates it.",
    )

    @field_validator("label")
    @classmethod
    def _label(cls, value: str | None) -> str | None:
        text = " ".join((value or "").split())
        return text or None


class SessionAnalysisAdoptionChange(BaseModel):
    before: SessionAnalysisSnapshotCounts
    after: SessionAnalysisSnapshotCounts
    conversations_change: int
    people_change: int
    success_rate_change: float | None


class SessionAnalysisThemeChange(BaseModel):
    theme_id: str
    name: str | None
    status: Literal["new", "both", "gone"] = Field(
        description="new: only in the later snapshot. gone: only in the earlier one. Themes are matched by id, so a renamed Theme stays `both`."
    )
    before: SessionAnalysisSnapshotCounts | None
    after: SessionAnalysisSnapshotCounts | None
    conversations_change: int | None
    people_change: int | None
    success_rate_change: float | None


class SessionAnalysisSnapshotComparison(BaseModel):
    before: SessionAnalysisSnapshotSummary
    after: SessionAnalysisSnapshotSummary
    adoption: SessionAnalysisAdoptionChange
    themes: list[SessionAnalysisThemeChange]


def launch_info() -> tuple[dict[str, Any], datetime | None]:
    first = session_facets_repo().first_conversation_start()
    configured = history.parse_launch_date(get_value("session_analysis", "launch_date", default=None))
    return history.resolve_launch(configured, first), first


def history_window(trend_range: TrendRange, *, now: datetime | None = None) -> dict[str, Any]:
    until = now or datetime.now(UTC)
    launch, first = launch_info()
    since = history.range_start(trend_range, until=until, launch=launch["date"], first_conversation=first)
    return {"since": since, "until": until, "launch": launch}


@router.get("/history", response_model=SessionAnalysisHistory)
def get_history(
    range: TrendRange = _RANGE,
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Success over time for the whole instance, in weekly buckets from the start of the range, oldest first.

    Counts analysed conversations by when they started, leaving out probe and test traffic and
    Correct Refusals. A week with fewer than `min_rate_count` conversations is marked
    `small_sample`, so a two-conversation week does not read as a real swing.
    """
    window = history_window(range)
    repo = session_facets_repo()
    buckets = repo.weekly_history(since=window["since"], until=window["until"])
    totals = repo.adoption(since=window["since"], until=window["until"])
    return {
        "range": range,
        "since": window["since"],
        "until": window["until"],
        "launch": window["launch"],
        "min_rate_count": history.MIN_RATE_COUNT,
        "weeks": history.weekly_series(buckets, since=window["since"], until=window["until"]),
        "totals": history.counts(totals["conversations"], totals["people"], totals["succeeded"]),
    }


def require_snapshots(_user: dict = Depends(require_transcript_access)) -> None:
    from app.switches import switch_value

    if not switch_value("session_analysis_snapshots"):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "session_analysis_snapshots_disabled",
                "message": "session analysis snapshots need the session_analysis_snapshots switch on",
            },
        )


def _snapshot(snapshot_id: str) -> dict[str, Any]:
    row = session_analysis_snapshots_repo().get(snapshot_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"no snapshot {snapshot_id}"})
    return row


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in ("id", "label", "taken_at", "as_of", "since", "backdated")}


@router.get("/snapshots", response_model=SessionAnalysisSnapshotList, dependencies=[Depends(require_snapshots)])
def list_snapshots(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
) -> dict:
    """Saved snapshots, newest `as_of` first, a page at a time."""
    rows = session_analysis_snapshots_repo().list(limit=limit + 1, offset=offset)
    return {"snapshots": rows[:limit], "next_offset": offset + limit if len(rows) > limit else None}


def _as_of_refused(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=[{"loc": ["body", "as_of"], "msg": message, "type": "value_error"}])


@router.post("/snapshots", response_model=SessionAnalysisSnapshot, status_code=201)
def create_snapshot(
    body: SessionAnalysisSnapshotCreate = Body(default_factory=SessionAnalysisSnapshotCreate),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_snapshots),
) -> dict:
    """Save a dated snapshot of adoption and success by Conversation Theme.

    It counts conversations since the launch date up to `as_of`, and over the four weeks
    before `as_of`. Themes are the ones that exist now, so a back-dated snapshot (an `as_of`
    before today) counts old conversations under today's Themes, and says so. Counts only:
    no people, conversations or summaries are stored.
    """
    now = datetime.now(UTC)
    as_of = now
    if body.as_of is not None:
        if body.as_of > now.date():
            raise _as_of_refused("Pick today or an earlier day.")
        as_of = min(now, history.day_start(body.as_of) + timedelta(days=1) - timedelta(microseconds=1))
    launch, _first = launch_info()
    since = history.day_start(launch["date"]) if launch["date"] is not None else None
    if since is not None and since >= as_of:
        raise _as_of_refused(f"Pick the launch day, {since.date().isoformat()}, or a later one.")
    recent_since = history.recent_since(as_of, since)
    facets = session_facets_repo()
    taxonomy = session_taxonomy_repo()
    payload = history.build_snapshot_payload(
        as_of=as_of,
        recent_since=recent_since,
        since=since,
        launch=launch,
        adoption=facets.adoption(since=since, until=as_of),
        recent_adoption=facets.adoption(since=recent_since, until=as_of),
        themes=taxonomy.node_health(level="theme", since=since or _EPOCH, until=as_of, window_on="conversation_start"),
        recent_themes=taxonomy.node_health(
            level="theme", since=recent_since, until=as_of, window_on="conversation_start"
        ),
    )
    row = session_analysis_snapshots_repo().create(
        label=body.label,
        taken_at=now,
        as_of=as_of,
        since=since,
        backdated=body.as_of is not None and body.as_of < now.date(),
        payload=payload,
    )
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.snapshot.create",
        resource=f"session_analysis_snapshot:{row['id']}",
        params={"snapshot_id": row["id"], "backdated": row["backdated"], "themes": len(payload["themes"])},
        result="success",
    )
    return row


@router.get(
    "/snapshots/compare", response_model=SessionAnalysisSnapshotComparison, dependencies=[Depends(require_snapshots)]
)
def compare_snapshots(
    before: str = Query(description="The earlier snapshot's id."),
    after: str = Query(description="The later snapshot's id."),
) -> dict:
    """Two snapshots side by side: adoption change, and each Theme as new, gone or in both.

    Themes are matched by id. A Theme renamed between the two stays one row under its later
    name; one merged into another or retired is `gone`, and one split off or discovered since
    is `new`. Themes are never matched by name.
    """
    a, b = _snapshot(before), _snapshot(after)
    return {"before": _summary(a), "after": _summary(b), **history.compare_payloads(a["payload"], b["payload"])}


@router.get(
    "/snapshots/{snapshot_id}", response_model=SessionAnalysisSnapshot, dependencies=[Depends(require_snapshots)]
)
def get_snapshot(snapshot_id: str) -> dict:
    """One snapshot with its counts."""
    return _snapshot(snapshot_id)


@router.get(
    "/snapshots/{snapshot_id}/download",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_snapshots)],
    responses={200: {"content": {"text/markdown": {}, "text/csv": {}}}},
)
def export_snapshot(
    snapshot_id: str,
    format: Literal["markdown", "csv"] = Query(default="markdown"),
) -> PlainTextResponse:
    """One snapshot as a Markdown report or a CSV table, rendered from the same counts."""
    row = _snapshot(snapshot_id)
    stamp = row["as_of"].date().isoformat()
    if format == "csv":
        body, media, extension = history.render_csv(row), "text/csv", "csv"
    else:
        body, media, extension = history.render_markdown(row), "text/markdown", "md"
    return PlainTextResponse(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="session-analysis-{stamp}.{extension}"'},
    )
