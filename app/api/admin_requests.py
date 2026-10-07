"""GET /api/admin/requests/summary — what is waiting for an admin decision.

The read model behind the `/admin/requests` page's "Other requests" rows, the
page's empty state and the sidebar badge. Built from the same signal
resolvers as the `/admin` overview cards (`app/web/admin_signals.py`), so the
numbers and destinations here cannot drift from the cards. Agent shares are
included in the total even though the page renders them inline from
`GET /api/admin/agents`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.access import require_admin
from app.services.admin_dashboard import resolve_request_signals
from app.web.admin_signals import REQUEST_SIGNAL_LABELS

router = APIRouter(prefix="/api/admin/requests", tags=["admin-requests"])


class RequestTypeSummary(BaseModel):
    key: str
    label: str
    count: int
    oldest_at: Optional[str] = None
    href: str


class RequestsSummary(BaseModel):
    total: int
    types: list[RequestTypeSummary]


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


@router.get("/summary", response_model=RequestsSummary)
async def requests_summary(_admin: dict = Depends(require_admin)) -> RequestsSummary:
    """One entry per request type that has something waiting, in overview
    order. Types with nothing waiting (or switched off on this instance) are
    omitted; ``total`` is the sum of the counts."""
    types = [
        RequestTypeSummary(
            key=r.key,
            label=REQUEST_SIGNAL_LABELS[r.key],
            count=r.count,
            oldest_at=_iso(r.signal.oldest_at) if r.signal else None,
            href=r.signal.href if r.signal else "",
        )
        for r in resolve_request_signals()
    ]
    return RequestsSummary(total=sum(t.count for t in types), types=types)
