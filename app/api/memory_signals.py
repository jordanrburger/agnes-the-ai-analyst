from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.access import require_admin
from src.repositories import memory_signals_repo
from src.session_analysis.signals import SIGNAL_KINDS

router = APIRouter(prefix="/api/memory/signals", tags=["memory"])


def _serialise(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("conversation_end", "created_at"):
        value = out.get(key)
        out[key] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


@router.get("")
def list_memory_signals(
    limit: int = Query(50, ge=1, le=200),
    kind: str | None = Query(None),
    _user: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Memory signals recorded by session analysis: what users taught, corrected or found missing. Admin only."""
    if kind is not None and kind not in SIGNAL_KINDS:
        raise HTTPException(
            status_code=422,
            detail={"error": "unknown_signal_kind", "allowed": list(SIGNAL_KINDS)},
        )
    repo = memory_signals_repo()
    return {
        "signals": [_serialise(row) for row in repo.list_signals(limit=limit, kind=kind)],
        "counts": repo.counts_by_kind(),
    }
