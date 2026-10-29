"""GET /api/admin/dashboard/signals — the `/admin` dashboard's "Needs fixing"
zone, fetched after first paint.

Split out from the page render because these signals read `sync_history` and
`usage_events` — the tables that grow without bound on a busy instance.
Serving them inline would make `/admin` the slowest page in the product and
would do it on the page an admin opens when something is already wrong. The
page renders its "Needs you" zone server-side (cheap COUNTs) and fills this
zone in behind a skeleton.

Deliberately NOT audit-logged, unlike the /api/admin/reports/* endpoints: this
is a UI-internal rollup polled by a page the caller is already authorised to
see, and every number in it is derived from pages that audit their own reads.
Logging a row per poll would bury real admin activity in `/admin` page loads.

Resolution, per-signal error isolation, and the TTL cache all live in
`app/services/admin_dashboard.py`; the row inventory lives in
`app/web/admin_signals.py`.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.services.admin_dashboard import nav_waiting, resolve_journey, resolve_needs_fixing, resolve_needs_you
from app.web.admin_signals import ZONE_NEEDS_FIXING

router = APIRouter(prefix="/api/admin/dashboard", tags=["admin-dashboard"])


class DashboardSignal(BaseModel):
    key: str
    title: str
    zone: str
    severity: Literal["action", "warn", "error"]
    failed: bool
    count: int
    href: Optional[str] = None
    blurb: str


class DashboardSignalsResponse(BaseModel):
    zone: str
    signals: list[DashboardSignal]


class SetupStepFact(BaseModel):
    n: int
    label: str


class SetupStepHealth(BaseModel):
    level: Literal["ok", "warn"]
    text: str
    href: Optional[str] = None


class SetupStepLink(BaseModel):
    href: str
    label: str


class SetupStep(BaseModel):
    key: str
    n: int
    title: str
    state: Literal["done", "current", "later"]
    done: bool
    failed: bool
    current: bool
    detail: str
    why: str
    facts: list[SetupStepFact]
    health: Optional[SetupStepHealth] = None
    href: str
    cta: str
    done_cta: str
    done_href: str
    aside: Optional[SetupStepLink] = None


class SetupChain(BaseModel):
    steps: list[SetupStep]
    complete: bool
    done_count: int
    total: int
    summary: str


class NavWaiting(BaseModel):
    section: str
    count: int
    label: str


class DashboardOverviewResponse(BaseModel):
    needs_you: list[DashboardSignal]
    setup: Optional[SetupChain] = None
    nav: list[NavWaiting] = Field(
        default_factory=list,
        description="The admin menu's waiting badges: each section with something waiting, its count and the "
        "label that names what waits.",
    )


@router.get("/overview", response_model=DashboardOverviewResponse)
async def dashboard_overview(_admin: dict = Depends(require_admin)) -> dict:
    """The setup chain, the "Needs you" approval queues of `/admin` and the admin menu's waiting badges.

    Both are cheap repo counts, resolved on every call. ``setup`` is null only
    when the whole chain failed to build; a step whose area could not be read
    comes back with ``failed: true``.
    """
    needs_you = resolve_needs_you()
    return {
        "needs_you": [r.as_dict() for r in needs_you],
        "setup": resolve_journey().get("setup"),
        "nav": nav_waiting(needs_you),
    }


@router.get("/signals", response_model=DashboardSignalsResponse)
async def dashboard_signals(_admin: dict = Depends(require_admin)) -> dict:
    """Signals in the "Needs fixing" zone that currently have something to say.

    Clear signals are omitted entirely rather than returned with ``count: 0``
    — an empty ``signals`` list IS the healthy state, and the page renders it
    as such. A signal whose resolver raised is returned with ``failed: true``
    so the page can say "couldn't check" instead of implying all-clear.
    """
    resolved = resolve_needs_fixing()
    return {
        "zone": ZONE_NEEDS_FIXING,
        "signals": [r.as_dict() for r in resolved],
    }
