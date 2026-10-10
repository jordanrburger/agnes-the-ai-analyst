from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import is_user_admin
from app.auth.dependencies import require_person_credential
from app.auth.elevation import elevation_paused
from src.audit_helpers import log_safe
from src.corporate_memory.curation import curated_domain_ids
from src.corporate_memory.review import ReviewError, decide, retire_item
from src.repositories import improvement_proposals_repo, memory_items_repo

router = APIRouter(prefix="/api/memory", tags=["memory"])

ProposalStatus = Literal["unverified", "verified", "rejected", "applied"]
ItemStatus = Literal["active", "retired"]


class MemoryEvidenceOut(BaseModel):
    id: str
    evidence_kind: str
    source: str | None
    thread_id: str | None
    user_id: str | None
    signal_kind: str | None
    statement: str
    evidence_quote: str
    conversation_end: str | None
    legacy_item_id: str | None
    confirmed_by_user: bool | None = None


class MemoryProposalSummaryOut(BaseModel):
    id: str
    target_kind: str
    action: str
    target_id: str | None
    status: str
    subject: str
    title: str
    statement: str
    audience: str
    audience_hint: str | None = None
    domain_ids: list[str]
    conflict_item_ids: list[str]
    support_distinct_users: int
    directive_findings: list[dict[str, Any]]
    policy_decision: str | None
    decided_by: str | None
    decided_at: str | None
    decision_note: str | None
    created_at: str | None


class MemoryProposalOut(MemoryProposalSummaryOut):
    evidence: list[MemoryEvidenceOut]


class MemoryProposalListResponse(BaseModel):
    proposals: list[MemoryProposalSummaryOut]


class MemoryItemOut(BaseModel):
    id: str
    status: str
    revision: int
    provenance: str
    verification: str
    legacy_required: bool
    title: str
    statement: str
    entities: list[str]
    audience: str
    domain_ids: list[str]
    proposal_id: str | None
    updated_at: str | None


class MemoryRevisionOut(BaseModel):
    revision: int
    title: str
    statement: str
    audience: str
    proposal_id: str | None
    created_by: str | None
    created_at: str | None


class MemoryItemDetailOut(MemoryItemOut):
    revisions: list[MemoryRevisionOut]


class MemoryItemListResponse(BaseModel):
    items: list[MemoryItemOut]


class MemoryDecisionOut(BaseModel):
    proposal: MemoryProposalOut
    item: MemoryItemOut | None


class MemoryProposalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    note: str | None = Field(None, max_length=2000)
    title: str | None = Field(None, max_length=200)
    statement: str | None = Field(None, max_length=4000)
    entities: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=50)
    audience: str | None = Field(None, max_length=200)
    domain_ids: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=50)


class MemoryRetireIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=2000)


class _Reviewer:
    def __init__(self, user: dict, curated: set[str] | None) -> None:
        self.user = user
        self.curated = curated

    @property
    def id(self) -> str:
        return str(self.user["id"])

    def sees(self, domain_ids: Sequence[str]) -> bool:
        return self.curated is None or bool(set(domain_ids) & self.curated)


def _forbidden() -> HTTPException:
    return HTTPException(status_code=403, detail={"error": "not_a_curator"})


def _reviewer(user: dict = Depends(require_person_credential)) -> _Reviewer:
    curated = curated_domain_ids(user)
    if curated is not None and not curated:
        if elevation_paused(user["id"]) and is_user_admin(user["id"]):
            raise HTTPException(status_code=403, detail={"error": "admin_elevation_paused"})
        raise _forbidden()
    return _Reviewer(user, curated)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    payload = row.get("payload") or {}
    return {
        "id": row["id"],
        "target_kind": row["target_kind"],
        "action": row["action"],
        "target_id": row.get("target_id"),
        "status": row["status"],
        "subject": row["subject"],
        "title": str(payload.get("title") or row["subject"]),
        "statement": str(payload.get("statement") or ""),
        "audience": str(payload.get("audience") or "all"),
        "audience_hint": payload.get("audience_hint"),
        "domain_ids": list(payload.get("domain_ids") or []),
        "conflict_item_ids": list(payload.get("conflict_item_ids") or []),
        "support_distinct_users": int(row.get("support_distinct_users") or 0),
        "directive_findings": list(row.get("directive_findings") or []),
        "policy_decision": row.get("policy_decision"),
        "decided_by": row.get("decided_by"),
        "decided_at": _iso(row.get("decided_at")),
        "decision_note": row.get("decision_note"),
        "created_at": _iso(row.get("created_at")),
    }


def _proposal_domains(row: dict[str, Any]) -> list[str]:
    return list((row.get("payload") or {}).get("domain_ids") or [])


def _fields(model: type[BaseModel], row: dict[str, Any], timestamp: str) -> dict[str, Any]:
    return {**{k: row.get(k) for k in model.model_fields}, timestamp: _iso(row.get(timestamp))}


def _proposal(row: dict[str, Any]) -> MemoryProposalOut:
    evidence = [
        MemoryEvidenceOut.model_validate(_fields(MemoryEvidenceOut, e, "conversation_end"))
        for e in row.get("evidence") or []
    ]
    return MemoryProposalOut.model_validate({**_summary(row), "evidence": evidence})


def _item(row: dict[str, Any]) -> MemoryItemOut:
    return MemoryItemOut.model_validate(_fields(MemoryItemOut, row, "updated_at"))


def _revision(row: dict[str, Any]) -> MemoryRevisionOut:
    return MemoryRevisionOut.model_validate(_fields(MemoryRevisionOut, row, "created_at"))


def _review_error(exc: ReviewError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


def _proposal_or_404(proposal_id: str) -> dict[str, Any]:
    row = improvement_proposals_repo().get(proposal_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "proposal_not_found"})
    return row


def _item_or_404(item_id: str) -> dict[str, Any]:
    row = memory_items_repo().get(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "item_not_found"})
    return row


def _curated_items(curated: set[str], domain_id: str | None, status: str | None, limit: int) -> list[dict[str, Any]]:
    domains = [d for d in ([domain_id] if domain_id else sorted(curated)) if d in curated]
    merged: dict[str, dict[str, Any]] = {}
    for domain in domains:
        for row in memory_items_repo().list_items(status=status, domain_id=domain, limit=limit):
            merged[row["id"]] = row
    rows = sorted(merged.values(), key=lambda r: r["id"])
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    return rows[:limit]


@router.get("/proposals", response_model=MemoryProposalListResponse)
def list_memory_proposals(
    status: ProposalStatus | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    reviewer: _Reviewer = Depends(_reviewer),
) -> MemoryProposalListResponse:
    """Memory proposals waiting for or past review. Admins see all; a domain curator sees proposals in their domains."""
    rows = improvement_proposals_repo().list(
        status=status,
        domain_ids=None if reviewer.curated is None else sorted(reviewer.curated),
        include_unassigned=reviewer.curated is None,
        limit=limit,
    )
    return MemoryProposalListResponse(proposals=[MemoryProposalSummaryOut.model_validate(_summary(r)) for r in rows])


@router.get("/proposals/{proposal_id}", response_model=MemoryProposalOut)
def get_memory_proposal(proposal_id: str, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryProposalOut:
    """One memory proposal with its evidence. Admins, or a curator of one of its domains."""
    row = _proposal_or_404(proposal_id)
    if not reviewer.sees(_proposal_domains(row)):
        raise _forbidden()
    return _proposal(row)


@router.patch("/proposals/{proposal_id}", response_model=MemoryDecisionOut)
def decide_memory_proposal(
    proposal_id: str, body: MemoryProposalDecisionIn, reviewer: _Reviewer = Depends(_reviewer)
) -> MemoryDecisionOut:
    """Approve (optionally with edits) or reject a memory proposal. Approval applies it to the item store.

    A curator rejects only a proposal whose domains are all domains they curate. A curator approves only when they
    also curate every domain the approval touches: the domains after any edit, and the current domains of the
    item it updates or retires and of every item a conflict resolution retires. A reject ignores edits.
    """
    edits = body.model_dump(exclude={"decision", "note"}, exclude_none=True) if body.decision == "approve" else {}
    try:
        result = decide(
            proposal_id,
            decision=body.decision,
            actor_id=reviewer.id,
            note=body.note,
            edits=edits,
            curated=reviewer.curated,
        )
    except ReviewError as exc:
        raise _review_error(exc) from exc
    item = result["item"]
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "decision": body.decision,
            "action": result["proposal"]["action"],
            "item_id": item["id"] if item else None,
            "edited": sorted(edits),
            "note": body.note,
        },
        result="success",
    )
    return MemoryDecisionOut(proposal=_proposal(result["proposal"]), item=_item(item) if item else None)


@router.get("/items", response_model=MemoryItemListResponse)
def list_memory_items(
    status: ItemStatus | None = Query(None),
    domain_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    reviewer: _Reviewer = Depends(_reviewer),
) -> MemoryItemListResponse:
    """Memory items in the store. Admins see all; a domain curator sees items in their domains."""
    if reviewer.curated is None:
        rows = memory_items_repo().list_items(status=status, domain_id=domain_id, limit=limit)
    else:
        rows = _curated_items(reviewer.curated, domain_id, status, limit)
    return MemoryItemListResponse(items=[_item(r) for r in rows])


@router.get("/items/{item_id}", response_model=MemoryItemDetailOut)
def get_memory_item(item_id: str, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryItemDetailOut:
    """One memory item with its revision history. Admins, or a curator of one of its domains.

    An admin sees every revision; a curator sees the revisions written while the item was in a domain they curate.
    """
    row = _item_or_404(item_id)
    if not reviewer.sees(row["domain_ids"]):
        raise _forbidden()
    revisions = [r for r in memory_items_repo().list_revisions(item_id) if reviewer.sees(r["domain_ids"])]
    return MemoryItemDetailOut.model_validate(
        {**_item(row).model_dump(), "revisions": [_revision(r) for r in revisions]}
    )


@router.post("/items/{item_id}/retire", response_model=MemoryItemOut)
def retire_memory_item(item_id: str, body: MemoryRetireIn, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryItemOut:
    """Retire a memory item so it is no longer delivered. Its history is kept.

    A curator retires only an item whose domains are all domains they curate.
    """
    try:
        retired = retire_item(item_id, curated=reviewer.curated)
    except ReviewError as exc:
        raise _review_error(exc) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.item_retire",
        resource=f"memory_item:{item_id}",
        params={"note": body.note},
        result="success",
    )
    return _item(retired)
