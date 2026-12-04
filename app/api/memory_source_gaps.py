from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from app.auth.dependencies import require_person_credential
from app.auth.super_admin import require_transcript_access
from app.services.admin_queue_notify import refreshes_admin_queue
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.corporate_memory.source_gap_routing import (
    RoutedGap,
    SourceGapError,
    confirm_suggested_gap_domains,
    gap_status_counts,
    list_source_gaps,
    merge_source_gaps,
    set_source_gap_domain,
)

router = APIRouter(prefix="/api/memory/source-gaps", tags=["memory"], dependencies=[Depends(require_transcript_access)])


class SourceGapLinkOut(BaseModel):
    question_id: str
    subject: str


class SourceGapSuggestionOut(BaseModel):
    gap_id: str
    title: str


class SourceGapDomainOut(BaseModel):
    domain_id: str
    name: str


class SourceGapOut(BaseModel):
    gap_id: str
    title: str
    statement: str
    gap_kind: Literal["fix", "knowledge"] | None
    status: Literal["open", "resolved", "dismissed"]
    people: int
    conversations: int
    created_at: str | None
    decided_at: str | None
    decided_by: str | None
    domain: SourceGapDomainOut | None
    domain_suggested: bool
    linked_questions: list[SourceGapLinkOut]
    suggested_merges: list[SourceGapSuggestionOut]


class SourceGapListResponse(BaseModel):
    gaps: list[SourceGapOut]
    status_counts: dict[str, int] = Field(
        default_factory=dict, description="How many gaps are open, resolved and dismissed, keyed by status."
    )


class SourceGapDomainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_id: str | None


class SourceGapMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gap_ids: list[str] = Field(..., min_length=2, max_length=200)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _domain_names(gaps: list[RoutedGap]) -> dict[str, str]:
    from src.repositories import memory_domains_repo

    names: dict[str, str] = {}
    for domain_id in sorted({g.domain_id for g in gaps if g.domain_id}):
        row = memory_domains_repo().get(domain_id)
        if row is not None:
            names[domain_id] = str(row["name"])
    return names


def _out(gap: RoutedGap, names: dict[str, str] | None = None) -> SourceGapOut:
    if names is None:
        names = _domain_names([gap])
    return SourceGapOut(
        gap_id=gap.gap_id,
        title=gap.title,
        statement=gap.statement,
        gap_kind=gap.gap_kind,
        status=gap.status,
        people=gap.people,
        conversations=gap.conversations,
        created_at=_iso(gap.created_at),
        decided_at=_iso(gap.row.get("decided_at")),
        decided_by=gap.row.get("decided_by"),
        domain=SourceGapDomainOut(domain_id=gap.domain_id, name=names[gap.domain_id])
        if gap.domain_id in names
        else None,
        domain_suggested=gap.domain_suggested and gap.domain_id in names,
        linked_questions=[SourceGapLinkOut(question_id=qid, subject=subject) for qid, subject in gap.linked_questions],
        suggested_merges=[SourceGapSuggestionOut(gap_id=gid, title=title) for gid, title in gap.suggested_merges],
    )


def _require_on() -> None:
    if not switch_value("corporate_memory_v2"):
        raise HTTPException(status_code=404, detail={"error": "not_found"})


def _error(exc: SourceGapError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


@router.get("", response_model=SourceGapListResponse)
def list_memory_source_gaps(
    status: Literal["open", "resolved", "dismissed"] = Query("open"),
    _user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> SourceGapListResponse:
    """Source gaps found in conversations, with their status, domain and the open questions they answer.

    `status` picks open (waiting), resolved (fixed at the source) or dismissed gaps. Gaps sort by distinct people,
    then conversations, then the longest waiting. `domain` is the domain an admin or the improvement run set, or,
    when none is set, one suggested from the wording of the domain and its knowledge (`domain_suggested`); a suggested domain
    is shown to admins only and reaches no curator until an admin confirms it.
    `linked_questions` names the open knowledge questions asked in the same conversations or worded alike. On an
    open gap, `suggested_merges` names the other open gaps worded alike, then those close in meaning (a stored
    bge-m3 embedding at cosine 0.75 or more), for an admin to merge. Resolve a gap
    that needs a fix (`gap_kind=fix`) with `PATCH /api/memory/proposals/{id}` `decision=approve`, and dismiss
    any gap with `decision=reject`. Admin only; `404 not_found` while company memory (`corporate_memory_v2`) is off.
    """
    _require_on()
    try:
        gaps = list_source_gaps(status)
    except SourceGapError as exc:
        raise _error(exc) from exc
    names = _domain_names(gaps)
    return SourceGapListResponse(gaps=[_out(gap, names) for gap in gaps], status_counts=gap_status_counts())


@router.put("/{gap_id}/domain", response_model=SourceGapOut)
@refreshes_admin_queue
def set_memory_source_gap_domain(
    gap_id: str,
    body: SourceGapDomainIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> SourceGapOut:
    """Set the domain of an open source gap, or clear it with `null`, so the gap reaches that domain's curators.

    Admin only. `422 unknown_domain` for a domain that does not exist, `404 gap_not_found` for an unknown gap,
    `409 gap_not_open` for a gap that was resolved, dismissed or merged; `404 not_found` while company memory (`corporate_memory_v2`) is off.
    """
    _require_on()
    try:
        gap = set_source_gap_domain(gap_id, domain_id=body.domain_id)
    except SourceGapError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.source_gap_domain_set",
        resource=f"improvement_proposal:{gap_id}",
        params={"domain_id": body.domain_id},
        result="success",
    )
    return _out(gap)


class SourceGapDomainConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gap_ids: list[str] = Field(..., min_length=1, max_length=500)


class SourceGapDomainConfirmOut(BaseModel):
    confirmed: int


@router.post("/domain-confirmations", response_model=SourceGapDomainConfirmOut)
@refreshes_admin_queue
def confirm_memory_source_gap_domains(
    body: SourceGapDomainConfirmIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> SourceGapDomainConfirmOut:
    """Confirm the suggested domain of each listed open source gap, so it is stored as the gap's domain.

    A gap with no domain takes the one suggested for it (`domain_suggested`); others are left as they are.
    `confirmed` counts the gaps that took their suggestion. Admin only. `404 gap_not_found` when none of the ids is
    an open gap; `404 not_found` while company memory (`corporate_memory_v2`) is off.
    """
    _require_on()
    try:
        confirmed = confirm_suggested_gap_domains(body.gap_ids)
    except SourceGapError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.source_gap_domains_confirmed",
        resource="improvement_proposal:bulk",
        params={"gap_ids": len(body.gap_ids), "confirmed": confirmed},
        result="success",
    )
    return SourceGapDomainConfirmOut(confirmed=confirmed)


@router.post("/merge", response_model=SourceGapOut)
@refreshes_admin_queue
def merge_memory_source_gaps(
    body: SourceGapMergeIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> SourceGapOut:
    """Merge open source gaps that describe the same gap into one, keeping every count.

    The gap backed by the most people keeps its id and wording and takes the conversations of the others, so its
    people and conversation counts cover them all; the others close as merged into it. A kept gap with no domain
    takes the first domain the others name. Admin only. `422 nothing_to_merge` when the ids name fewer than two
    gaps, `404 gap_not_found` for an unknown id, `409 gap_not_open` for a gap that is no longer open;
    `404 not_found` while company memory (`corporate_memory_v2`) is off.
    """
    _require_on()
    try:
        gap = merge_source_gaps(body.gap_ids, actor_id=user["id"])
    except SourceGapError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.source_gaps_merged",
        resource=f"improvement_proposal:{gap.gap_id}",
        params={"gap_ids": body.gap_ids},
        result="success",
    )
    return _out(gap)
