from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.artifacts.access import human_id
from app.auth.access import require_admin, require_admin_not_agent_token
from src.audit_helpers import log_safe

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/artifacts", tags=["artifacts"])

NOTIFY_KIND = "artifact_public_link_admin_off"

Section = Literal["attention", "usage", "exposure", "live_data", "reading", "services"]


class _Out(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class _SectionBase(_Out):
    window_days: int
    as_of: str
    definitions: dict[str, str] = {}


class AttentionCondition(_Out):
    id: str
    label: str
    definition: str
    link: str
    count: int | None = Field(description="Null when the condition could not be checked.")
    status: Literal["ok", "could_not_check"]


class AttentionSection(_SectionBase):
    section: Literal["attention"]
    conditions: list[AttentionCondition]


class UsageTiles(_Out):
    artifacts: int
    trashed: int
    versions: int
    recorded_version_bytes: int
    owners: int
    created_in_window: int
    versions_in_window: int


class UsageWeek(_Out):
    week: str
    created: int
    versions: int


class UsageOwner(_Out):
    user_id: str
    name: str | None = None
    email: str | None = None
    kind: Literal["person", "service_account"]
    state: Literal["active", "deactivated"]
    agent_version_share: float | None = Field(description="Null when the owner has published no version.")
    artifacts: int
    versions: int
    bytes: int
    share: float | None = None
    last_publish: str | None = None
    concentrated: bool


class UsageSurface(_Out):
    channel: Literal["web_session", "mcp", "cli_api", "scheduler", "unknown"]
    web_detail: Literal["editor", "chat_file", "other"] | None = None
    author: Literal["person", "agent", "personal_agent"]
    versions: int
    people: int


class PersonalAgentUse(_Out):
    enabled_people: int
    people_with_run: int


class ArtifactKinds(_Out):
    document: int
    sheet: int
    space: int


class UsageSection(_SectionBase):
    section: Literal["usage"]
    tiles: UsageTiles
    weekly: list[UsageWeek]
    owners: list[UsageOwner]
    owners_total: int
    surface_coverage_pct: float | None = Field(description="Null when no version was published in the window.")
    surfaces: list[UsageSurface]
    personal_agent: PersonalAgentUse
    by_kind: ArtifactKinds


class PublicLinkTiles(_Out):
    total: int
    with_password: int
    without_password: int
    with_live_data: int


class ExposureTiles(_Out):
    private: int
    groups_or_people: int
    instance: int
    public_link_active: PublicLinkTiles
    with_guests: int
    active_guests: int


class RequestedChange(_Out):
    by: str | None = None
    at: str | None = None


class OutsideArtifact(_Out):
    artifact_id: str
    title: str
    title_hidden: bool
    owner_user_id: str
    owner_name: str | None = None
    owner_email: str | None = None
    level: Literal["public_link", "guests"]
    guests: bool
    password: bool
    live_data: bool
    last_requested_change: RequestedChange | None = None
    read_events_in_window: int
    anonymous_read_events: int


class ExposureSection(_SectionBase):
    section: Literal["exposure"]
    tiles: ExposureTiles
    outside: list[OutsideArtifact]
    outside_total: int
    outside_page: int
    outside_page_size: int


class LiveDataTiles(_Out):
    none: int
    shared: int
    viewer: int
    latest_attempt_failed: int
    oldest_failing_success_age_s: float | None = None


class DataIdentity(_Out):
    user_id: str
    name: str | None = None
    email: str | None = None
    active: bool | None = None
    artifacts: int
    audience_groups: int | None = None
    failing: int
    last_success_age_s: float | None = None


class CodeReviewCounts(_Out):
    by_state: dict[str, int]
    oldest_held: str | None = None


class LiveDataSection(_SectionBase):
    section: Literal["live_data"]
    tiles: LiveDataTiles
    identities: list[DataIdentity]
    identities_total: int
    code_review: CodeReviewCounts


class ReadingWeek(_Out):
    week: str
    read_events: int
    named_readers: int
    guest_readers: int
    anonymous_read_events: int


class UtmSource(_Out):
    source: str
    visits: int


class TopRead(_Out):
    artifact_id: str
    title: str
    title_hidden: bool
    read_events: int
    anonymous_read_events: int


class ReadingSection(_SectionBase):
    section: Literal["reading"]
    weekly: list[ReadingWeek]
    visits: int
    engaged_visits: int
    median_active_s: float | None = None
    median_scroll_pct: float | None = None
    utm_sources: list[UtmSource]
    watches: int
    follows: int
    webhooks: int
    comments: int
    decisions: int
    published_never_read: int
    reads_from: str | None = None
    visits_from: str | None = None
    visits_retention_days: int
    top_read: list[TopRead]


class PreviewQueue(_Out):
    queued: int
    running: int
    oldest_queued_age_s: float | None = None
    backfill_remaining: int
    backfill_per_hour: int
    backfill_eta_s: float | None = None


class RenderJobs(_Out):
    retained_minutes: int
    by_status: dict[str, int]


class StoreProbe(_Out):
    model_config = ConfigDict(extra="allow")

    ok: bool
    error: str | None = None


class ServicesSection(_SectionBase):
    section: Literal["services"]
    queue: PreviewQueue
    failed_now: int
    heads_without_preview: int
    render_times: Literal["not_measured"]
    render_jobs: RenderJobs
    store_probe: StoreProbe | None = None
    blobs_pending_delete: int
    retry_cap: int


OverviewResponse = Annotated[
    AttentionSection | UsageSection | ExposureSection | LiveDataSection | ReadingSection | ServicesSection,
    Field(discriminator="section"),
]


class AdminArtifactReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class PublicLinkOffResponse(_Out):
    artifact_id: str
    visibility: str
    public_link_active: bool
    owner_notified: bool


class PreviewRetryResponse(_Out):
    requeued: int
    remaining: int
    cap: int


class AdminArtifactInventoryOwner(_Out):
    user_id: str
    name: str | None = None
    email: str | None = None
    kind: Literal["person", "service_account"]
    state: Literal["active", "deactivated", "unknown"] = Field(
        description="unknown when the owner's account no longer exists."
    )


class AdminArtifactInventoryVersion(_Out):
    number: int
    at: str | None = None


class AdminArtifactInventoryRow(_Out):
    artifact_id: str
    title: str
    title_hidden: bool
    kind: Literal["document", "sheet", "space"]
    status: str
    import_state: str | None = None
    origin: str
    owner: AdminArtifactInventoryOwner
    sharing: Literal["private", "people", "groups", "everyone", "public_link"]
    public_link: bool
    public_link_password: bool
    everyone: bool
    groups: bool
    people: bool
    guests: bool
    live_data: bool
    data_mode: str
    created_at: str | None = None
    original_created_at: str | None = None
    last_version: AdminArtifactInventoryVersion | None = None
    opens: int
    readers: int
    opens_recorded: bool
    last_opened_at: str | None = None
    last_changed_at: str | None = None
    last_activity_at: str | None = None


class AdminArtifactInventoryPage(_Out):
    data: list[AdminArtifactInventoryRow]
    has_more: bool
    next_cursor: str | None = None
    total: int
    as_of: str
    window_days: int
    opens_recorded_from: str | None = None
    open_counts_on: bool
    titles_shown: bool
    csv_row_cap: int = Field(description="The most rows one CSV download holds.")
    definitions: dict[str, str] = {}


def _gate(user: Any = Depends(require_admin)) -> None:
    from app.artifacts.access import ensure_artifacts_enabled
    from src.repositories import artifacts_overview_repo

    artifacts_overview_repo()
    ensure_artifacts_enabled()


def _reason(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        raise HTTPException(status_code=422, detail={"error": "reason_required", "message": "a reason is required"})
    return stripped


@router.get("/overview", response_model=OverviewResponse, dependencies=[Depends(_gate)])
def artifacts_overview(
    section: Section = Query("attention"),
    window: int = Query(30, description="Days counted as in window: 7, 30 or 90."),
    page: int = Query(1, ge=1, le=10000, description="Page of the exposure list, 20 artifacts a page."),
    q: str = Query(
        "",
        max_length=200,
        description="Search the exposure list: owner name, email and artifact id, and titles when you can read "
        "every artifact. Every word must match.",
    ),
    user: Any = Depends(require_admin),
) -> dict:
    """One section of the instance-wide artifacts overview (Admin > Activity >
    Artifacts): counts, sizes, owners and states, never content. Titles follow
    the Artifact handover rule; anything else is "Hidden artifact". Each
    section and window is reused for ``artifacts.admin_overview.cache_seconds``
    (default 60). The exposure list is paged with ``page``, 20 a page. A condition that
    could not be checked has ``count: null`` and ``status: could_not_check``."""
    from app.services.artifacts_overview import WINDOWS, overview

    if window not in WINDOWS:
        raise HTTPException(
            status_code=422, detail={"error": "invalid_window", "message": "window must be 7, 30 or 90 days"}
        )
    return overview(section, window, user, page, q)


@router.get(
    "/inventory",
    response_model=AdminArtifactInventoryPage,
    dependencies=[Depends(_gate)],
)
def artifacts_inventory(
    q: str = Query(
        "",
        max_length=200,
        description="Search titles you can see, owner names and emails and artifact ids. Every word must match.",
    ),
    sharing: list[str] | None = Query(
        None, description="private, people, groups, everyone or public_link; repeat for several."
    ),
    guests: bool | None = Query(None, description="Only artifacts with (true) or without (false) active guests."),
    owner_state: list[str] | None = Query(None, description="active, deactivated or unknown; repeatable."),
    owner: str | None = Query(
        None, max_length=200, description="Only artifacts this owner has: a user id or an exact email."
    ),
    status: list[str] | None = Query(None, description="draft, final or trashed; repeatable. Default all."),
    kind: list[str] | None = Query(None, description="document, sheet or space; repeatable."),
    live_data: bool | None = Query(None, description="Only artifacts with (true) or without (false) live data."),
    max_opens: int | None = Query(None, ge=0, le=1_000_000_000, description="At most this many opens in window."),
    inactive_days: int | None = Query(None, ge=0, le=36_500, description="Last activity is older than this many days."),
    min_age_days: int | None = Query(
        None, ge=0, le=36_500, description="Created in this instance at least this many days ago."
    ),
    window: int = Query(30, description="Days counted for opens and readers: 7, 30 or 90."),
    sort: str = Query(
        "last_activity",
        description="title, owner, sharing, status, created, last_version, opens, last_opened or last_activity.",
    ),
    direction: str = Query("desc", description="asc or desc; empty values sort last either way."),
    limit: int | None = Query(None, ge=1, le=200, description="Rows a page, default 50, at most 200."),
    cursor: str | None = Query(None, max_length=8192, description="The next_cursor of the previous page."),
    format: Literal["json", "csv"] = Query("json", description="csv downloads every matching row, no paging."),
    user: Any = Depends(require_admin),
) -> Any:
    """Every artifact on the instance as one filterable list (admin): title,
    owner, sharing, status, versions, opens and last activity, never content.
    Every admin sees every title, from the web, the CLI or an agent token,
    except a Brain page they cannot read, which stays "Hidden artifact". Built
    once per window from Postgres and reused for
    ``artifacts.admin_overview.cache_seconds``. The cursor is sealed and
    carries the last row's sort position, so the next page continues after it on any process,
    even when the list was read again in between; a row whose sort value
    changed between pages can move, and the CSV is the one consistent copy.
    ``422 invalid_cursor`` or ``cursor_mismatch`` for a cursor of another
    list, ``422 too_many_rows``
    when a CSV would exceed ``csv_row_cap`` (50,000) rows. Audit read
    ``artifact.admin.inventory``."""
    from app.services.artifacts_overview import (
        INVENTORY_PAGE_SIZE,
        InventoryRequestError,
        inventory_csv,
        inventory_filters,
        inventory_page,
    )
    from src.repositories.artifacts_overview_pg import InventoryTooLarge

    try:
        if format == "csv" and (cursor is not None or limit is not None):
            raise InventoryRequestError(
                422, "csv_not_paged", "a CSV download holds every matching row; leave out cursor and limit"
            )
        filters = inventory_filters(
            window=window,
            q=q,
            sharing=sharing,
            guests=guests,
            owner_state=owner_state,
            owner=owner,
            status=status,
            kind=kind,
            live_data=live_data,
            max_opens=max_opens,
            inactive_days=inactive_days,
            min_age_days=min_age_days,
            sort=sort,
            direction=direction,
        )
        if format == "csv":
            export = inventory_csv(user, filters)
            rows, total, titles_shown, as_of = export.rows, export.total, export.titles_shown, export.as_of
        else:
            body = inventory_page(user, filters, limit or INVENTORY_PAGE_SIZE, cursor)
            rows, total, titles_shown, as_of = len(body["data"]), body["total"], body["titles_shown"], body["as_of"]
    except InventoryRequestError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    except InventoryTooLarge as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "too_many_artifacts",
                "message": f"the instance holds {exc.artifacts} artifacts, more than the inventory lists ({exc.cap})",
            },
        ) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.admin.inventory",
        resource="artifacts/inventory",
        params={
            "format": format,
            "window": window,
            "sort": filters.sort,
            "direction": filters.direction,
            "filters": filters.used(),
            "q_chars": len(filters.q),
            "rows": rows,
            "total": total,
            "titles_shown": titles_shown,
            "paged": cursor is not None,
        },
    )
    if format == "csv":
        return StreamingResponse(
            export.lines,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="artifact-inventory-{as_of[:10]}.csv"',
                "Cache-Control": "no-store",
                "X-Export-As-Of": as_of,
            },
        )
    return body


def _owner_notice(artifact_id: str, reason: str, ref: str) -> dict[str, Any]:
    from app.notifications import INBOX_BODY_MAX, inbox_envelope
    from src.notification_wording import row_body

    envelope = inbox_envelope(
        {
            "kind": NOTIFY_KIND,
            "url": f"/artifacts/{artifact_id}",
            "title": "An admin turned off your artifact's public link",
            "body": row_body(
                "The old link and its link words stop working; you can turn a new public link on",
                f"Reason: {reason}",
            )[:INBOX_BODY_MAX],
            "event_key": f"{NOTIFY_KIND}:{ref}",
            "target_type": "artifact",
            "target_id": artifact_id,
        }
    )
    if envelope is None:
        raise HTTPException(status_code=500, detail={"error": "notice_invalid", "message": "owner notice is invalid"})
    return envelope


def _toast_owner(owner_id: str, artifact_id: str, notice: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(owner_id, {**notice, "artifact_id": artifact_id}, inbox=False)
    except Exception:
        logger.warning("artifacts: live public link off notice failed for %s", artifact_id, exc_info=True)


@router.post("/{artifact_id}/public-link/off", response_model=PublicLinkOffResponse, dependencies=[Depends(_gate)])
def turn_off_public_link(
    artifact_id: str,
    body: AdminArtifactReasonBody,
    user: Any = Depends(require_admin_not_agent_token),
) -> dict:
    """Turn off one artifact's public link (admin). The link token is replaced,
    so the old link stops working; group, people and guest sharing stays as it
    was and visibility never widens to the whole instance. The owner gets the
    reason in a notification and can turn the link back on (a new link). The
    audit row ``artifact.public_link.admin_off`` stores the reason's length and
    a reference, never its text. ``409 invalid_state`` when it has no public
    link."""
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    reason = _reason(body.reason)
    repo = artifacts_repo()
    pub = repo.get(artifact_id)
    if pub is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such artifact"})
    ref = uuid.uuid4().hex
    notice = _owner_notice(artifact_id, reason, ref)
    try:
        updated, notified = service().admin_end_public_link(actor=user, artifact_id=artifact_id, notice=notice)
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    if notified:
        _toast_owner(str(pub.get("owner_user_id") or ""), artifact_id, notice)
    log_safe(
        user_id=human_id(user),
        action="artifact.public_link.admin_off",
        resource=artifact_id,
        params={
            "reason_chars": len(reason),
            "reason_ref": ref,
            "owner_user_id": pub.get("owner_user_id"),
            "had_password": bool(pub.get("password_hash")),
            "data_mode": pub.get("data_mode") or "none",
            "owner_notified": notified,
            "actor_is_admin": True,
        },
    )
    from app.services.artifacts_overview import reset_cache

    reset_cache()
    return {
        "artifact_id": artifact_id,
        "visibility": str(updated.get("visibility")),
        "public_link_active": False,
        "owner_notified": notified,
    }


@router.post("/previews/retry-failed", response_model=PreviewRetryResponse, dependencies=[Depends(_gate)])
def retry_failed_previews(body: AdminArtifactReasonBody, user: Any = Depends(require_admin)) -> dict:
    """Queue failed previews of current versions again (admin), at most
    ``artifacts.admin_overview.retry_cap`` (default 500) per call; repeating is
    safe and deletes nothing. Every preview security check still runs when the
    preview renders. Returns how many were queued and how many failed ones
    remain. The audit row ``artifact.preview.admin_retry`` stores the reason's
    length and a reference, never its text."""
    from app.services.artifacts_overview import reset_cache, retry_cap
    from src.repositories import artifact_previews_repo

    reason = _reason(body.reason)
    cap = retry_cap()
    result = artifact_previews_repo().retry_failed(limit=cap)
    log_safe(
        user_id=human_id(user),
        action="artifact.preview.admin_retry",
        resource="artifacts/previews",
        params={
            "reason_chars": len(reason),
            "reason_ref": hashlib.sha256(reason.encode()).hexdigest()[:16],
            "requeued": result["requeued"],
            "remaining": result["remaining"],
            "cap": cap,
        },
    )
    if result["requeued"]:
        _wake_previews()
    reset_cache()
    return {**result, "cap": cap}


def _wake_previews() -> None:
    try:
        from app.render import previews

        previews.kick()
    except Exception:
        logger.warning("artifacts: could not wake the preview worker", exc_info=True)


__all__ = ["router"]
