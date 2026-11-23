from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, StringConstraints

from app.auth.dependencies import require_person_credential
from src.audit_helpers import log_safe
from src.corporate_memory.delivery import AUDIENCE_ALL, audience_for, delivery_enabled, select_items
from src.corporate_memory.item_reports import NOTE_MAX_CHARS, ReportRefused, report_item
from src.repositories import RequiresPostgresBackend, memory_domains_repo, memory_items_repo, use_pg

router = APIRouter(prefix="/api/memory/received", tags=["memory"])


class ReceivedItemOut(BaseModel):
    id: str
    revision: int
    title: str
    statement: str
    domain_ids: list[str]
    domain_names: list[str]
    scope: str
    audience: str = Field(description="Deprecated: the same value as scope; removed in the next release.")
    evidence_count: int
    dismissed: bool
    disputed: bool = Field(
        default=False,
        description="A newer statement contradicts this item and a person has not decided which one holds yet.",
    )
    updated_at: str | None


class ReceivedItemsResponse(BaseModel):
    items: list[ReceivedItemOut]


class ItemReportIn(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NOTE_MAX_CHARS)]


class ItemReportOut(BaseModel):
    status: str


def _received(user: dict, *, include_dismissed: bool) -> list[tuple[dict[str, Any], bool]]:
    if not use_pg():
        raise RequiresPostgresBackend("memory items you receive")
    if not delivery_enabled():
        return []
    audience = audience_for(user)
    if not include_dismissed:
        return [(item, False) for item in select_items(audience, disputed=True)]
    everything = select_items(replace(audience, dismissed=frozenset()), disputed=True)
    return [(item, item["id"] in audience.dismissed) for item in everything]


def received_item_count(user: dict) -> int | None:
    if not delivery_enabled():
        return None
    return len(select_items(audience_for(user)))


def _out(rows: list[tuple[dict[str, Any], bool]]) -> list[ReceivedItemOut]:
    if not rows:
        return []
    names = {d["id"]: d["name"] for d in memory_domains_repo().list(limit=10_000)}
    counts = memory_items_repo().conversation_counts(
        [item["id"] for item, _ in rows], reader=MemoryReader.organisation()
    )
    out = []
    for item, dismissed in rows:
        updated = item.get("updated_at")
        domain_ids = [str(d) for d in item.get("domain_ids") or []]
        out.append(
            ReceivedItemOut(
                id=item["id"],
                revision=int(item["revision"]),
                title=item.get("title") or "",
                statement=item.get("statement") or "",
                domain_ids=domain_ids,
                domain_names=[names[d] for d in domain_ids if d in names],
                scope=item.get("scope") or AUDIENCE_ALL,
                audience=item.get("scope") or AUDIENCE_ALL,
                evidence_count=counts.get(item["id"], 0),
                dismissed=dismissed,
                disputed=bool(item.get("disputed")),
                updated_at=updated.isoformat() if isinstance(updated, datetime) else updated,
            )
        )
    return out


def _received_or_404(user: dict, item_id: str) -> dict[str, Any]:
    for item, _ in _received(user, include_dismissed=True):
        if item["id"] == item_id:
            return item
    raise HTTPException(status_code=404, detail={"error": "item_not_found"})


def _one(user: dict, item_id: str) -> ReceivedItemOut:
    rows = [row for row in _received(user, include_dismissed=True) if row[0]["id"] == item_id]
    return _out(rows)[0]


@router.get("", response_model=ReceivedItemsResponse)
def list_received_items(
    include_dismissed: bool = Query(False),
    user: dict = Depends(require_person_credential),
) -> ReceivedItemsResponse:
    """The memory items Agnes uses when it answers you, with how many conversations taught each one.

    `include_dismissed=true` also lists the items you dismissed, marked `dismissed`.
    """
    return ReceivedItemsResponse(items=_out(_received(user, include_dismissed=include_dismissed)))


@router.put("/{item_id}/dismissal", response_model=ReceivedItemOut)
def dismiss_received_item(item_id: str, user: dict = Depends(require_person_credential)) -> ReceivedItemOut:
    """Stop an item reaching you. It still reaches everyone else, and restoring it brings it back."""
    _received_or_404(user, item_id)
    memory_items_repo().dismiss(user["id"], item_id)
    log_safe(user_id=user["id"], action="memory.item_dismissed", resource=f"memory_item:{item_id}")
    return _one(user, item_id)


@router.delete("/{item_id}/dismissal", status_code=204)
def restore_received_item(item_id: str, user: dict = Depends(require_person_credential)) -> Response:
    """Undo a dismissal: the item reaches you again."""
    _received_or_404(user, item_id)
    memory_items_repo().restore(user["id"], item_id)
    log_safe(user_id=user["id"], action="memory.item_restored", resource=f"memory_item:{item_id}")
    return Response(status_code=204)


@router.post("/{item_id}/reports", response_model=ItemReportOut, status_code=202)
def report_received_item(
    item_id: str, body: ItemReportIn, user: dict = Depends(require_person_credential)
) -> ItemReportOut:
    """Report a problem with an item you receive. It goes to a reviewer as a correction; the item is unchanged until one approves a change.

    At most five reports a day per person (`429 report_limit`).
    """
    item = _received_or_404(user, item_id)
    try:
        report_item(item, user_id=user["id"], note=body.note)
    except ReportRefused as exc:
        raise HTTPException(status_code=exc.status_code, detail={"error": exc.code}) from exc
    log_safe(user_id=user["id"], action="memory.item_reported", resource=f"memory_item:{item_id}")
    return ItemReportOut(status="queued_for_review")
