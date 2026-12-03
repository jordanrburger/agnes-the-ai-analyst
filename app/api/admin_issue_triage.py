from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.api.issues import IssueResponderMoveView, withheld_filters
from app.auth.access import require_admin
from app.services.issue_responders import history_moves, responder_name, responder_ref
from src.audit_helpers import log_safe
from src.issue_responders import live_targets
from src.issue_triage import (
    MOVE_FAILED,
    MOVE_TRIAGE,
    MOVE_UNSURE,
    HistoryMove,
    Responder,
    Rubric,
    RubricError,
    default_group_id,
    load_rubric,
    resolve_responder,
    rubric_from_row,
    triage_on,
    validate_rubric,
)
from src.repositories import issue_reports_repo, issue_triage_repo
from src.repositories.issue_reports_pg import UnknownHistoryCursor

router = APIRouter(prefix="/api/admin/issue-triage", tags=["issue-triage"])


class ResponderBody(BaseModel):
    """One responder: who answers a kind of issue report."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Stable id, lowercase letters, digits, `-` or `_`; `default` is reserved.")
    name: str = Field(description="Display name.")
    description: str = Field(description="What this responder takes; triage reads it.")
    kind: Literal["group", "support_tracker"] = Field(
        description="`group`: an instance group answers in Agnes. `support_tracker`: sent to the support tracker."
    )
    group_id: str | None = Field(default=None, description="The group, for a `group` responder.")
    sensitive: bool = Field(
        default=False,
        description="Its reports skip the answer-first hold and go straight to it.",
    )


class RubricBody(BaseModel):
    """The rubric an admin saves. The read-only fields of the rubric as read are accepted and ignored."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_read_only(cls, data: Any) -> Any:
        if isinstance(data, dict):
            read_only = RubricView.model_fields.keys() - cls.model_fields.keys()
            return {k: v for k, v in data.items() if k not in read_only}
        return data

    responders: list[ResponderBody] = Field(default_factory=list)
    coordinators_group_id: str | None = Field(
        default=None,
        description="The group behind the default responder. Empty: the system Admin group.",
    )
    coordinators_description: str | None = Field(
        default=None,
        description="What the coordinators take on purpose, beyond reports nobody else takes; triage reads it.",
    )
    enabled: bool = Field(default=False, description="Whether new reports wait for triage.")


class RubricView(BaseModel):
    """The instance's rubric and its default responder."""

    responders: list[ResponderBody]
    coordinators_group_id: str | None
    coordinators_description: str | None
    default_group_id: str | None
    enabled: bool
    enabled_at: datetime | None
    updated_at: datetime | None
    updated_by: str | None


def _require_switch() -> None:
    if not triage_on():
        raise HTTPException(status_code=404, detail={"error": "issue_triage_disabled", "message": "Not found"})


def _view(row: dict[str, Any] | None) -> RubricView:
    rubric = rubric_from_row(row)
    return RubricView(
        responders=[ResponderBody(**r.as_dict()) for r in rubric.responders],
        coordinators_group_id=rubric.coordinators_group_id,
        coordinators_description=rubric.coordinators_description,
        default_group_id=default_group_id(rubric),
        enabled=rubric.enabled,
        enabled_at=rubric.enabled_at,
        updated_at=(row or {}).get("updated_at"),
        updated_by=(row or {}).get("updated_by"),
    )


@router.get("/rubric", response_model=RubricView)
def get_rubric(user: dict = Depends(require_admin)) -> RubricView:
    """The issue triage rubric: the responders, the coordinators group and whether it is on."""
    _require_switch()
    return _view(issue_triage_repo().get_rubric())


@router.put("/rubric", response_model=RubricView)
async def put_rubric(body: RubricBody, user: dict = Depends(require_admin)) -> RubricView:
    """Replace the issue triage rubric.

    Refused with 400 when a responder is malformed or names a group that does
    not exist, and with 409 `coordinators_empty` when the group behind the
    default responder has no active members. Switching it on records the
    moment: reports filed before it are sent to the support tracker as before.
    """
    _require_switch()
    raw = body.model_dump()

    def _save() -> dict[str, Any]:
        repo = issue_triage_repo()
        try:
            rubric = validate_rubric(raw)
        except RubricError as e:
            status = 409 if e.code == "coordinators_empty" else 400
            raise HTTPException(status_code=status, detail={"error": e.code, "message": str(e)}) from e
        return repo.save_rubric(
            responders=[r.as_dict() for r in rubric.responders],
            coordinators_group_id=rubric.coordinators_group_id,
            coordinators_description=rubric.coordinators_description,
            enabled=body.enabled,
            updated_by=user.get("id"),
        )

    view = await run_in_threadpool(lambda: _view(_save()))
    log_safe(
        user_id=user.get("id"),
        action="issue.triage_rubric_saved",
        resource="issue_triage_rubric",
        params={"responders": len(body.responders), "enabled": body.enabled},
    )
    return view


HEALTH_WAITING_SHOWN = 50
HEALTH_REPORTS_PER_RESPONDER = 10


class TriageReportRef(BaseModel):
    """One open report, oldest first."""

    id: str
    number: int
    title: str
    created_at: datetime
    assigned_at: datetime | None = Field(
        default=None, description="When the report got its current responder; null while it waits for triage."
    )


class TriageResponderLoad(BaseModel):
    """The open reports one responder has."""

    id: str
    name: str
    kind: str
    open: int
    oldest_created_at: datetime | None
    reports: list[TriageReportRef] = Field(description=f"The {HEALTH_REPORTS_PER_RESPONDER} oldest.")


class TriageRates(BaseModel):
    """How triage decided over the window: picked a responder, was unsure, or failed."""

    triaged: int
    decided: int
    unsure: int
    failed: int
    unsure_rate: float | None
    failure_rate: float | None


class TriageHealth(BaseModel):
    """Who holds the open reports, how triage decided lately, and what still waits for it."""

    enabled: bool
    since: datetime = Field(description="Start of the window: 7 days back, or the rubric's last save if later.")
    rates: TriageRates
    waiting_count: int
    waiting: list[TriageReportRef] = Field(description=f"The {HEALTH_WAITING_SHOWN} oldest reports waiting.")
    responders: list[TriageResponderLoad]


def _ref(row: dict[str, Any]) -> TriageReportRef:
    return TriageReportRef(
        id=row["id"],
        number=row["number"],
        title=row["title"],
        created_at=row["created_at"],
        assigned_at=row["set_at"] if row["state"] != "waiting" else None,
    )


def _rates(moves: dict[str, int]) -> TriageRates:
    decided, unsure, failed = moves.get(MOVE_TRIAGE, 0), moves.get(MOVE_UNSURE, 0), moves.get(MOVE_FAILED, 0)
    total = decided + unsure + failed
    return TriageRates(
        triaged=total,
        decided=decided,
        unsure=unsure,
        failed=failed,
        unsure_rate=unsure / total if total else None,
        failure_rate=failed / total if total else None,
    )


def _loads(rubric: Rubric, rows: list[dict[str, Any]]) -> list[TriageResponderLoad]:
    known: dict[str | None, Responder] = {}
    held: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    for row in rows:
        rid = row["responder_id"]
        if rid not in known:
            known[rid] = resolve_responder(rubric, rid)
            counts[known[rid].id] = counts.get(known[rid].id, 0) + int(row["responder_open"])
        held.setdefault(known[rid].id, []).append(row)
    out = []
    for responder in live_targets(rubric):
        mine = held.get(responder.id, [])
        out.append(
            TriageResponderLoad(
                **responder_ref(responder),
                open=counts.get(responder.id, 0),
                oldest_created_at=mine[0]["created_at"] if mine else None,
                reports=[_ref(r) for r in mine[:HEALTH_REPORTS_PER_RESPONDER]],
            )
        )
    return out


def _health(user: dict) -> TriageHealth:
    from app.services.instance_doctor import TRIAGE_HEALTH_WINDOW_DAYS

    triage = issue_triage_repo()
    row = triage.get_rubric()
    rubric = rubric_from_row(row)
    since = datetime.now(UTC) - timedelta(days=TRIAGE_HEALTH_WINDOW_DAYS)
    if row and row.get("updated_at") and row["updated_at"] > since:
        since = row["updated_at"]
    rows = issue_reports_repo().triage_load(
        per_responder=HEALTH_REPORTS_PER_RESPONDER,
        waiting=HEALTH_WAITING_SHOWN,
        **withheld_filters(user),
    )
    waiting = [r for r in rows if r["state"] == "waiting"]
    return TriageHealth(
        enabled=rubric.enabled,
        since=since,
        rates=_rates(triage.count_triage_moves(within_seconds=TRIAGE_HEALTH_WINDOW_DAYS * 86400)),
        waiting_count=int(waiting[0]["responder_open"]) if waiting else 0,
        waiting=[_ref(r) for r in waiting],
        responders=_loads(rubric, [r for r in rows if r["state"] != "waiting"]),
    )


@router.get("/health", response_model=TriageHealth)
async def get_health(user: dict = Depends(require_admin)) -> TriageHealth:
    """Triage health: each responder's open reports and their age, how often triage was unsure or failed over the
    last 7 days (or since the rubric was last saved), and the reports still waiting for triage. Reports from pages
    the caller has no right to read are left out."""
    _require_switch()
    return await run_in_threadpool(_health, user)


HISTORY_DAYS = 30
HISTORY_PAGE = 100
HISTORY_MAX_PAGE = 500
SUMMARY_COUNTS = ("received", "passed_on", "declined", "withdrawn", "resolved")


class ResponderHistoryMove(IssueResponderMoveView):
    """One move of one report: who it went from and to, who moved it and when."""

    id: str = Field(description="The move; pass it as `cursor` to read the moves before it.")
    report_id: str
    number: int
    title: str
    from_id: str | None = Field(default=None, description="The responder the report left; null for a first triage.")
    to_id: str = Field(description="The responder the report went to, or kept for a resolve or a tracker move.")


class ResponderHistorySummary(BaseModel):
    """What one responder did with reports over the period, each a count of distinct reports."""

    id: str
    name: str
    kind: str | None = Field(default=None, description="`group` or `support_tracker`; null when no longer known.")
    received: int = Field(description="Reports triaged, reassigned, withdrawn, relinked or declined to it.")
    passed_on: int = Field(description="Reports a person reassigned or sent back from it to another responder.")
    declined: int = Field(description="Reports the support tracker declined (the support tracker only).")
    withdrawn: int = Field(description="Reports withdrawn from the support tracker (the support tracker only).")
    resolved: int = Field(description="Reports resolved while it held them, in Agnes or by the support tracker.")


class ResponderHistory(BaseModel):
    """Which reports went to which responder over a period, and how they moved."""

    since: datetime
    until: datetime
    responders: list[ResponderHistorySummary] = Field(description="Per responder; on the first page only.")
    total: int | None = Field(
        default=None, description="Moves matching the filters in the period; on the first page only."
    )
    moves: list[ResponderHistoryMove] = Field(description="Newest first.")
    next_cursor: str | None = Field(default=None, description="Pass as `cursor` for the next, older page.")


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _summary(rubric: Rubric, rows: list[dict[str, Any]]) -> list[ResponderHistorySummary]:
    counted = {row["responder_id"]: row for row in rows}
    known = {r.id: r for r in live_targets(rubric)}
    ids = list(known) + sorted(
        (rid for rid in counted if rid not in known), key=lambda rid: responder_name(rubric, rid).lower()
    )
    out = []
    for rid in ids:
        row = counted.get(rid, {})
        out.append(
            ResponderHistorySummary(
                id=rid,
                name=responder_name(rubric, rid),
                kind=known[rid].kind if rid in known else row.get("kind"),
                **{count: row.get(count, 0) for count in SUMMARY_COUNTS},
            )
        )
    return out


def _history(
    user: dict,
    *,
    since: datetime,
    until: datetime,
    responder: str | None,
    moves: Sequence[str],
    search: str | None,
    limit: int,
    cursor: str | None,
) -> ResponderHistory:
    rubric = load_rubric()
    reports = issue_reports_repo()
    hidden = withheld_filters(user)
    try:
        rows, total = reports.responder_history(
            since=since,
            until=until,
            responder_id=responder,
            moves=moves,
            search=search,
            limit=limit + 1,
            cursor=cursor,
            **hidden,
        )
    except UnknownHistoryCursor as e:
        raise HTTPException(
            status_code=400, detail={"error": "invalid_cursor", "message": "`cursor` names no move"}
        ) from e
    page = rows[:limit]
    return ResponderHistory(
        since=since,
        until=until,
        responders=[] if cursor else _summary(rubric, reports.responder_summary(since=since, until=until, **hidden)),
        total=total,
        moves=[ResponderHistoryMove(**m) for m in history_moves(rubric, page)],
        next_cursor=page[-1]["id"] if len(rows) > limit else None,
    )


@router.get("/history", response_model=ResponderHistory)
async def get_history(
    since: datetime | None = Query(
        default=None, description=f"Start of the period; default {HISTORY_DAYS} days before `until`."
    ),
    until: datetime | None = Query(default=None, description="End of the period, exclusive; default now."),
    responder: str | None = Query(default=None, description="Only moves to or from this responder id."),
    move: list[HistoryMove] = Query(default=[], description="Only these move kinds."),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Only reports whose title holds every word, ignoring case and accents; `#42` or `42` also matches report 42.",
    ),
    limit: int = Query(default=HISTORY_PAGE, ge=1, le=HISTORY_MAX_PAGE),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
) -> ResponderHistory:
    """Responder history: which reports went to which responder over a period and how they moved (triaged,
    reassigned, sent to or withdrawn from the support tracker, declined, relinked, resolved), with who moved them
    and when, newest first; and per responder, how many reports it received, passed on, had declined or withdrawn,
    and resolved. Reports from pages the caller has no right to read are left out."""
    _require_switch()
    end = _utc(until) if until else datetime.now(UTC)
    start = _utc(since) if since else end - timedelta(days=HISTORY_DAYS)
    if start >= end:
        raise HTTPException(
            status_code=400, detail={"error": "invalid_period", "message": "`since` must be before `until`"}
        )
    return await run_in_threadpool(
        lambda: _history(
            user,
            since=start,
            until=end,
            responder=responder,
            moves=move,
            search=q,
            limit=limit,
            cursor=cursor,
        )
    )
