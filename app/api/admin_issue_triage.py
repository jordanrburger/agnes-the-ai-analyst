from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.issue_responders import live_targets
from src.issue_triage import (
    MOVE_FAILED,
    MOVE_TRIAGE,
    MOVE_UNSURE,
    Responder,
    Rubric,
    RubricError,
    default_group_id,
    resolve_responder,
    rubric_from_row,
    triage_on,
    validate_rubric,
)
from src.repositories import issue_reports_repo, issue_triage_repo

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


class RubricBody(BaseModel):
    """The rubric an admin saves."""

    model_config = ConfigDict(extra="forbid")

    responders: list[ResponderBody] = Field(default_factory=list)
    coordinators_group_id: str | None = Field(
        default=None,
        description="The group behind the default responder. Empty: the system Admin group.",
    )
    enabled: bool = Field(default=False, description="Whether new reports wait for triage.")


class RubricView(BaseModel):
    """The instance's rubric and its default responder."""

    responders: list[ResponderBody]
    coordinators_group_id: str | None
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
            responders, coordinators = validate_rubric(raw)
        except RubricError as e:
            status = 409 if e.code == "coordinators_empty" else 400
            raise HTTPException(status_code=status, detail={"error": e.code, "message": str(e)}) from e
        return repo.save_rubric(
            responders=[r.as_dict() for r in responders],
            coordinators_group_id=coordinators,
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
    counted: set[str | None] = set()
    for row in rows:
        rid = row["responder_id"]
        if rid not in known:
            known[rid] = resolve_responder(rubric, rid)
        target = known[rid].id
        held.setdefault(target, []).append(row)
        if rid not in counted:
            counted.add(rid)
            counts[target] = counts.get(target, 0) + int(row["responder_open"])
    out = []
    for responder in live_targets(rubric):
        mine = held.get(responder.id, [])
        out.append(
            TriageResponderLoad(
                id=responder.id,
                name=responder.name,
                kind=responder.kind,
                open=counts.get(responder.id, 0),
                oldest_created_at=mine[0]["created_at"] if mine else None,
                reports=[_ref(r) for r in mine[:HEALTH_REPORTS_PER_RESPONDER]],
            )
        )
    return out


def _health(user: dict) -> TriageHealth:
    from app.api.issues import _withheld_pages, _withheld_surface
    from app.services.instance_doctor import TRIAGE_HEALTH_WINDOW_DAYS

    row = issue_triage_repo().get_rubric()
    rubric = rubric_from_row(row)
    window = TRIAGE_HEALTH_WINDOW_DAYS * 86400
    since = datetime.now(UTC) - timedelta(seconds=window)
    if row and row.get("updated_at") and row["updated_at"] > since:
        since = row["updated_at"]
    rows = issue_reports_repo().triage_load(
        per_responder=HEALTH_WAITING_SHOWN,
        exclude_surface=_withheld_surface(user),
        exclude_pages=_withheld_pages(user),
    )
    waiting = [r for r in rows if r["state"] == "waiting"]
    return TriageHealth(
        enabled=rubric.enabled,
        since=since,
        rates=_rates(issue_triage_repo().count_triage_moves(within_seconds=window)),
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
