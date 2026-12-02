from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.admin_sharepoint import (
    _require_sharepoint_enabled,
    _resolved_token,
    _sharepoint_connection_or_404,
    _validate_graph_id,
)
from app.auth.access import require_admin
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from connectors.sharepoint import purview_labels
from src.audit_helpers import log_safe
from src.repositories import sharepoint_label_observations_repo

router = APIRouter(
    prefix="/api/admin/sharepoint/connections/{connection_id}/labels",
    tags=["admin"],
    dependencies=[Depends(_require_sharepoint_enabled)],
)


class LabelFilterState(BaseModel):
    mode: str
    excluded_label_ids: list[str]
    connection_ids: list[str]
    max_reads_per_run: int
    on_unreadable: str
    applies_to_connection: bool


class LabelItem(BaseModel):
    item_id: str
    drive_id: str
    scope_id: str
    ext: str
    outcome: str
    label_ids: list[str]
    decision: str
    purged_at: str | None
    reads: int
    http_status: int | None
    error_code: str
    latency_ms: int | None
    size_bytes: int | None
    ctag: str | None
    etag: str | None
    prev_label_ids: list[str] | None
    prev_ctag: str | None
    label_changed_at: str | None
    ctag_moved: bool | None
    first_seen_at: str
    last_seen_at: str


class LabelTotals(BaseModel):
    items: int
    reads: int
    skipped: int
    would_skip: int
    purged: int
    first_seen_at: str | None
    last_seen_at: str | None


class LabelScopeRow(BaseModel):
    scope_id: str
    items: int
    labelled: int
    skipped: int
    would_skip: int


class LabelExtensionRow(BaseModel):
    ext: str
    outcome: str
    count: int


class LabelChanges(BaseModel):
    total: int
    ctag_moved: int
    ctag_unchanged: int
    sample: list[LabelItem]


class LabelSummary(BaseModel):
    connection_id: str
    settings: LabelFilterState
    totals: LabelTotals
    by_outcome: dict[str, int]
    by_decision: dict[str, int]
    by_label: dict[str, int]
    by_scope: list[LabelScopeRow]
    by_extension: list[LabelExtensionRow]
    label_changes: LabelChanges


class LabelItems(BaseModel):
    data: list[LabelItem]
    has_more: bool
    next_cursor: str | None


class LabelProbeRequest(BaseModel):
    drive_id: str = Field(min_length=1, max_length=512)
    item_id: str = Field(min_length=1, max_length=512)


class LabelProbe(BaseModel):
    outcome: str
    http_status: int | None
    error_code: str
    label_ids: list[str]
    latency_ms: int
    excluded_label_match: bool
    decision_if_enforced: str


def _state(connection_id: str) -> LabelFilterState:
    settings = purview_labels.configured_settings()
    return LabelFilterState(
        mode=settings.mode,
        excluded_label_ids=sorted(settings.excluded_label_ids),
        connection_ids=sorted(settings.connection_ids),
        max_reads_per_run=settings.max_reads_per_run,
        on_unreadable=settings.on_unreadable,
        applies_to_connection=settings.applies_to(connection_id),
    )


@router.get("/summary", response_model=LabelSummary)
def label_summary(connection_id: str) -> Any:
    """Counts of what the sensitivity-label reads found on this connection, by outcome, label, library and
    extension, plus the files whose label changed and whether their cTag moved with it."""
    _sharepoint_connection_or_404(connection_id)
    summary = sharepoint_label_observations_repo().summary(connection_id)
    return {"connection_id": connection_id, "settings": _state(connection_id), **summary}


@router.get("/items", response_model=LabelItems)
def label_items(
    connection_id: str,
    outcome: purview_labels.LabelOutcome | None = None,
    decision: purview_labels.LabelDecision | None = None,
    label_id: str | None = Query(default=None, max_length=64),
    scope_id: str | None = Query(default=None, max_length=512),
    ext: str | None = Query(default=None, max_length=16),
    changed: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
) -> Any:
    """Drill-down over the recorded label reads, most recently read first: item id, library, extension, outcome,
    label ids and decision. File names and paths are never stored. `next_cursor` names the next page."""
    _sharepoint_connection_or_404(connection_id)
    try:
        key = decode_key_cursor(cursor, parts=2)
        after = (datetime.fromisoformat(key[0]), key[1]) if key else None
    except ValueError:
        raise_invalid_cursor()
    items, has_more = sharepoint_label_observations_repo().items(
        connection_id,
        outcome=outcome.value if outcome else None,
        decision=decision.value if decision else None,
        label_id=label_id,
        scope_id=scope_id,
        ext=ext,
        changed=changed,
        limit=limit,
        after=after,
    )
    next_cursor = encode_key_cursor([items[-1]["last_seen_at"], items[-1]["item_id"]]) if has_more and items else None
    return {"data": items, "has_more": has_more, "next_cursor": next_cursor}


@router.post("/probe", response_model=LabelProbe)
async def label_probe(connection_id: str, body: LabelProbeRequest, user: dict = Depends(require_admin)) -> Any:
    """Read the sensitivity labels of one file now, with this connection's credentials. Nothing is stored and
    nothing is skipped or removed."""
    row = await run_in_threadpool(_sharepoint_connection_or_404, connection_id)
    _validate_graph_id(body.drive_id, "drive_id")
    _validate_graph_id(body.item_id, "item_id")
    token = await _resolved_token(row)
    reading = await purview_labels.read_labels(purview_labels.FixedTokenAuth(token), body.drive_id, body.item_id)
    settings = purview_labels.configured_settings()
    enforced = replace(settings, mode="enforce")
    log_safe(
        user_id=user["id"],
        action="sharepoint_connection.label_probe",
        resource=f"connection:{connection_id}",
        params={"drive_id": body.drive_id, "item_id": body.item_id, "outcome": reading.outcome.value},
    )
    return {
        "outcome": reading.outcome.value,
        "http_status": reading.status,
        "error_code": reading.code,
        "label_ids": list(reading.label_ids),
        "latency_ms": reading.latency_ms,
        "excluded_label_match": bool(settings.excluded_label_ids.intersection(reading.label_ids)),
        "decision_if_enforced": purview_labels.decide(enforced, reading).value,
    }
