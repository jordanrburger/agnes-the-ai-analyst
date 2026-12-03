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

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.services.admin_dashboard import (
    nav_signals,
    nav_waiting_sections,
    rail_waiting,
    resolve_journey,
    resolve_needs_fixing,
    resolve_needs_you,
    tab_counts,
)
from app.services.server_resources import collect_resources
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


class TabWaiting(BaseModel):
    href: str
    count: int
    label: str


class RailWaiting(BaseModel):
    attention: dict[str, int]
    hints: dict[str, str]


class DashboardOverviewResponse(BaseModel):
    needs_you: list[DashboardSignal]
    setup: Optional[SetupChain] = None
    server_resources: bool = False
    nav: list[NavWaiting] = Field(
        default_factory=list,
        description="The admin menu's waiting badges: each section with something waiting, its count and the "
        "label that names what waits.",
    )
    tabs: list[TabWaiting] = Field(
        default_factory=list,
        description="The admin section tabs' waiting counts: each tab with something waiting, its href, its count "
        "and the label that names what waits. They add up to the section's badge in `nav`.",
    )
    rail_waiting: RailWaiting | None = None


class DiskUsageModel(BaseModel):
    path: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    free_ratio: Optional[float] = None


class DiskResources(BaseModel):
    data: Optional[DiskUsageModel] = None
    state: Optional[DiskUsageModel] = None
    floor_bytes: Optional[int] = None
    status: Optional[Literal["ok", "warning", "error"]] = None


class ExtractSourceSize(BaseModel):
    source: str
    bytes: int
    files: int


class ExtractsResources(BaseModel):
    total_bytes: Optional[int] = None
    sources: list[ExtractSourceSize]


class MemoryResources(BaseModel):
    total_bytes: Optional[int] = None
    available_bytes: Optional[int] = None
    limit_bytes: Optional[int] = None
    used_bytes: Optional[int] = None


class CpuResources(BaseModel):
    logical_count: Optional[int] = None
    quota_cores: Optional[float] = None
    load_1m: Optional[float] = None
    load_5m: Optional[float] = None
    load_15m: Optional[float] = None


class ServerResourcesResponse(BaseModel):
    disk: DiskResources
    extracts: ExtractsResources
    memory: MemoryResources
    cpu: CpuResources


@router.get("/overview", response_model=DashboardOverviewResponse)
def dashboard_overview(_admin: dict = Depends(require_admin)) -> dict:
    """The setup chain, the "Needs you" approval queues of `/admin` and the admin menu's and tabs' waiting badges.

    Both are cheap repo counts, resolved on every call. ``setup`` is null only
    when the whole chain failed to build; a step whose area could not be read
    comes back with ``failed: true``.
    """
    from app.switches import switch_value

    needs_you = resolve_needs_you()
    signals = nav_signals(needs_you)
    attention, hints = rail_waiting(signals)
    return {
        "needs_you": [r.as_dict() for r in needs_you],
        "setup": resolve_journey().get("setup"),
        "server_resources": bool(switch_value("admin_server_resources")),
        "nav": nav_waiting_sections(attention, hints),
        "tabs": tab_counts(signals),
        "rail_waiting": {"attention": attention, "hints": hints},
    }


@router.get("/resources", response_model=ServerResourcesResponse)
async def dashboard_resources(_admin: dict = Depends(require_admin)) -> dict:
    """Server resources of this instance: the data disk, the size of the
    synced extracts per source, memory and CPU.

    Every field is best effort: what the host or container does not expose
    comes back ``null``. The numbers are memoised for about 30 seconds.
    Answers 404 while the ``admin_server_resources`` switch is off.
    """
    from app.switches import switch_value

    if not switch_value("admin_server_resources"):
        raise HTTPException(status_code=404)
    return await asyncio.to_thread(collect_resources)


@router.get("/signals", response_model=DashboardSignalsResponse)
def dashboard_signals(_admin: dict = Depends(require_admin)) -> dict:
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
