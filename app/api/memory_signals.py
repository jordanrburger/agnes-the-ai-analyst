from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.super_admin import require_transcript_access
from src.repositories import memory_signals_repo
from src.session_analysis.record import SIGNALS_PROMPT_VERSION
from src.session_analysis.signals import SIGNAL_KINDS

router = APIRouter(prefix="/api/memory/signals", tags=["memory"])


class MemorySignalOut(BaseModel):
    id: str
    source: str
    thread_id: str
    signal_ordinal: int
    prompt_version: int
    conversation_end: str | None
    user_id: str | None
    signal_kind: str
    subject: str
    statement: str
    evidence_quote: str
    evidence_turn_ids: list[int]
    audience_hint: str | None
    entities: list[str]
    pii_findings: list[str]
    model: str | None
    created_at: str | None
    origin: str
    turn_id: str | None = None
    confirmed_by_user: bool | None = None
    consumed_by_proposal_id: str | None = None


class MemorySignalsResponse(BaseModel):
    signals: list[MemorySignalOut]
    counts: dict[str, int]


def _serialise(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("conversation_end", "created_at"):
        value = out.get(key)
        out[key] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


@router.get("", response_model=MemorySignalsResponse)
def list_memory_signals(
    limit: int = Query(50, ge=1, le=200),
    kind: str | None = Query(None),
    _user: dict = Depends(require_transcript_access),
) -> MemorySignalsResponse:
    """Memory signals from the current version of session analysis: what users taught or corrected, where the documented data sources are wrong or silent, and what knowledge was missing, and facts users chose to suggest for everyone. Admin only."""
    if kind is not None and kind not in SIGNAL_KINDS:
        raise HTTPException(
            status_code=422,
            detail={"error": "unknown_signal_kind", "allowed": list(SIGNAL_KINDS)},
        )
    repo = memory_signals_repo()
    return MemorySignalsResponse(
        signals=[
            MemorySignalOut(**_serialise(row))
            for row in repo.list_signals(
                limit=limit,
                kind=kind,
                prompt_version=SIGNALS_PROMPT_VERSION,
                include_direct=True,
                reader=MemoryReader.organisation(),
            )
        ],
        counts=repo.counts_by_kind(
            prompt_version=SIGNALS_PROMPT_VERSION, include_direct=True, reader=MemoryReader.organisation()
        ),
    )
