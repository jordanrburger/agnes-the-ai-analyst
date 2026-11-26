"""User-facing detail endpoints for the v49 unified stack (Task 6.6).

These power the drill-down pages introduced in Phase 8:

* ``GET /api/data-packages/{slug}``  → catalog drill-down at /catalog/p/<slug>
* ``GET /api/memory/domains/{slug}`` → memory drill-down at /memory/d/<slug>

Authorization: any user with a grant (any tier) on the resource can read its
metadata + child items. Admins bypass the grant check. The two GETs also emit
``data_package.view`` / ``memory_domain.view`` events to ``usage_events`` per
Section 9.2 of the design spec.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

import duckdb
from starlette.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.table_docs import TableGotcha, normalize_gotchas, normalize_platforms
from app.auth.access import _allowed_ids_for_user, can_access, is_unrestricted_admin
from app.auth.dependencies import _get_db, get_current_user
from app.auth.elevation import admin_reach
from app.instance_config import get_stack_auto_membership
from app.resource_types import ResourceType
from app.services.package_overview import named_package_tables
from app.services import package_access_requests as access_requests
from app.services.restricted_tables import access_requests_enabled, passthrough_table_ids, table_access
from app.services.stack_resolver import UNDELIVERABLE_STATUSES, StackResolver
from src.data_package_quality import QualityReport, report_summary, reports_shown, shown_report
from src.rbac import get_accessible_ids
from src.request_memo import request_memo_scope
from src.repositories import (
    data_packages_repo,
    memory_domains_repo,
    sync_state_repo,
    table_registry_repo,
    usage_repo,
    user_stack_subscriptions_repo,
)
from src.sharepoint_access import turn_marks
from src.sync_state_key import sync_state_row_for_registry_row

logger = logging.getLogger(__name__)

router = APIRouter(tags=["stack-views"])


class MemoryDomainItemSummary(BaseModel):
    id: str
    title: str | None = None
    content: str | None = None
    status: str | None = None
    revision: int | None = None
    scope: str | None = None
    audience: str | None = Field(None, description="Deprecated: the same value as scope; removed in the next release.")
    disputed: bool = Field(
        False,
        description="An open proposal contradicts this item, so agents receive it marked as disputed until it is decided.",
    )


class MemoryDomainDetailResponse(BaseModel):
    id: str
    slug: str
    name: str | None = None
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    requirement: Literal["available", "required"]
    in_stack: bool
    in_stack_is_local: bool
    items: list[MemoryDomainItemSummary]


def _emit_view(
    *,
    event_type: str,
    user: dict,
    slug: str,
    source: str | None,
) -> None:
    try:
        usage_repo().emit_server_event(
            event_type=event_type,
            user_id=user["id"],
            username=user.get("email") or user["id"],
            props={"slug": slug, "source": source or "direct"},
        )
    except Exception:
        logger.warning("usage_events emit failed for %s", event_type)


def _require_access(user: dict, rt: ResourceType, resource_id: str, conn, requested: str) -> None:
    if not can_access(user["id"], rt.value, resource_id, conn):
        raise HTTPException(
            status_code=403,
            detail=f"access_denied:{rt.value}:{requested}",
        )


# ---------------------------------------------------------------------------
# Data Packages — user-facing drill-down
# ---------------------------------------------------------------------------


def package_detail_payload(pkg_id: str) -> dict | None:
    """The data-package detail hero: name/description/icon/color, its
    tables, and related MCP tools. Extracted from `view_data_package` so a
    second reader (the Library `data_package` kind, `app/api/library.py`)
    shares this exact projection instead of re-deriving it (task-3-review
    I-3 — the earlier `app.api.data_packages.package_detail_payload`
    dropped `related_tools` and is deleted in favour of this one).

    Returns ``None`` for an unknown id. RBAC and the `data_package.view`
    telemetry stay in the route below — a second caller (the Library) has
    already decided visibility through its own caller-scoped row match
    before it ever reaches here, so re-emitting the view event or
    re-checking the grant would be duplicated, not defence in depth.
    """
    repo = data_packages_repo()
    pkg = repo.get(pkg_id)
    if not pkg:
        return None
    tables = named_package_tables(pkg_id)
    related_tools = repo.list_tools(pkg_id)
    return {
        "id": pkg["id"],
        "slug": pkg["slug"],
        "name": pkg["name"],
        "description": pkg.get("description"),
        "icon": pkg.get("icon"),
        "color": pkg.get("color"),
        "tables": tables,
        "related_tools": related_tools,
        "quality": report_summary(shown_report(pkg_id)),
    }


def require_readable_package(user: dict, pkg: dict, conn) -> None:
    from app.services.stack_resolver import HIDDEN_STATUSES

    unrestricted = is_unrestricted_admin(user, conn)
    if (pkg.get("status") or "prod") in HIDDEN_STATUSES and not unrestricted:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    if unrestricted:
        return
    granted = get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)
    if granted is None:
        granted = _allowed_ids_for_user(user["id"], ResourceType.DATA_PACKAGE.value, conn)
    if pkg["id"] not in granted:
        raise HTTPException(status_code=403, detail=f"not_shared:data package:{pkg['slug']}")


def package_stack_state(user: dict, pkg_id: str, conn) -> tuple[bool, bool, bool]:
    from app.services.stack_resolver import StackResolver

    resolver = StackResolver(conn)
    effective_required = resolver.is_required(user["id"], ResourceType.DATA_PACKAGE, pkg_id)
    entry = next((e for e in resolver.stack(user["id"], ResourceType.DATA_PACKAGE) if e.id == pkg_id), None)
    return effective_required, entry is not None, bool(entry and entry.materialized)


@router.get("/api/data-packages/{slug}")
async def view_data_package(
    slug: str,
    source: str | None = Query(None, description="Originating page hint for telemetry (browse|my-stack)"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Public-ish detail view — slug-keyed for stable URLs."""
    repo = data_packages_repo()
    pkg = repo.get_by_slug(slug)
    if not pkg:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    require_readable_package(user, pkg, conn)
    _emit_view(event_type="data_package.view", user=user, slug=slug, source=source)
    payload = await run_in_threadpool(package_detail_payload, pkg["id"])
    if payload is None:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    return payload


class DataPackageTableAccess(BaseModel):
    state: Literal["no_access", "partial", "passthrough"]
    reason: str
    hidden_columns: list[str] = []


class DataPackageTableRequest(BaseModel):
    id: str
    status: Literal["pending", "opened", "declined"]
    destination: Literal["url", "webhook"]
    requested_at: str | None = None
    decided_at: str | None = None
    receiver_request_id: str | None = None
    status_url: str | None = None
    decision_note: str | None = None
    form_url: str | None = None


class DataPackageRequestAccess(BaseModel):
    destination: Literal["url", "webhook"]


class DataPackageDetailTable(BaseModel):
    id: str
    name: str
    display_name: str | None = None
    description: str | None = None
    query_mode: str = "local"
    source_type: str | None = None
    last_sync: str | None = None
    size_bytes: int = 0
    rows: int | None = None
    grain: str | None = None
    platforms: list[str] = []
    partition_col: str | None = None
    history: str | None = None
    gotchas: list[TableGotcha] = []
    sample_questions: list[str] = []
    access: DataPackageTableAccess | None = None
    access_request: DataPackageTableRequest | None = None


class DataPackageDefinition(BaseModel):
    kind: str
    id: str
    name: str
    summary: str
    certified: bool


class DataPackageDetail(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    long_description: str | None = None
    when_to_use: list[str] = []
    when_not_to_use: list[str] = []
    publisher_kind: str | None = None
    category: str | None = None
    tags: list[str] = []
    owner_name: str | None = None
    owner_team: str | None = None
    example_questions: list[str] = []
    tables: list[DataPackageDetailTable]
    effective_requirement: str
    in_stack: bool
    materialized: bool
    deliverable: bool = True
    total_size_bytes: int
    badges: list[str]
    definitions: list[DataPackageDefinition] = []
    quality_report: QualityReport | None = None
    quality_reports_shown: bool = False
    request_access: DataPackageRequestAccess | None = None


def _package_detail(pkg: dict, user: dict, conn) -> DataPackageDetail:
    effective_required, in_stack, materialized = package_stack_state(user, pkg["id"], conn)

    table_rows = named_package_tables(pkg["id"])
    table_repo = table_registry_repo()
    sync_states = {s["table_id"]: s for s in sync_state_repo().get_all_states()}
    full_rows = {tr["id"]: table_repo.get(tr["id"]) or {} for tr in table_rows}
    show_access = access_requests_enabled()
    passthrough_ids = passthrough_table_ids(r for r in full_rows.values() if r.get("id")) if show_access else set()
    tables = []
    access_by_table: dict = {}
    for tr in table_rows:
        full = full_rows[tr["id"]]
        access = table_access(tr["id"], user, passthrough_ids) if show_access else None
        access_by_table[tr["id"]] = access
        st = sync_state_row_for_registry_row(full or tr, sync_states) or {}
        size = st.get("file_size_bytes") or 0
        last_sync = st.get("last_sync")
        tables.append(
            {
                "id": tr["id"],
                "name": tr["name"],
                "display_name": tr["display_name"],
                "description": full.get("description"),
                "query_mode": full.get("query_mode") or "local",
                "source_type": full.get("source_type"),
                "last_sync": last_sync.isoformat() if hasattr(last_sync, "isoformat") else last_sync,
                "size_bytes": size,
                "rows": st.get("rows"),
                "grain": full.get("grain"),
                "platforms": normalize_platforms(full.get("platforms")),
                "partition_col": full.get("partition_col"),
                "history": full.get("history"),
                "gotchas": normalize_gotchas(full.get("gotchas")),
                "sample_questions": full.get("sample_questions") or [],
                "access": access,
                "access_request": None,
            }
        )
    mode = access_requests.destination() if show_access else access_requests.OFF
    if mode != access_requests.OFF and isinstance(user, dict) and user.get("id"):
        states = access_requests.reader_request_states(pkg, user, access_by_table)
        for table in tables:
            row = states.get(table["id"])
            if row is not None:
                table["access_request"] = access_requests.public_request(
                    row, access_requests.form_url(row, pkg, str(user.get("email") or ""))
                )

    badges: list[str] = []
    created_at = pkg.get("created_at")
    if isinstance(created_at, datetime):
        ts = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
        if (datetime.now(UTC) - ts) < timedelta(days=30):
            badges.append("new")

    total_size = sum(t["size_bytes"] for t in tables)
    definitions: list[dict] = []
    from app.instance_config import get_knowledge_enabled

    if get_knowledge_enabled():
        from app.library_definitions import package_definitions

        try:
            definitions = package_definitions([n for t in tables for n in (t["name"], t["id"])], user, conn)
        except Exception:
            logger.warning("package definitions unavailable for %s", pkg["slug"], exc_info=True)
            definitions = []
    return {
        "id": pkg["id"],
        "slug": pkg["slug"],
        "name": pkg["name"],
        "description": pkg.get("description"),
        "long_description": pkg.get("long_description"),
        "when_to_use": pkg.get("when_to_use") or [],
        "when_not_to_use": pkg.get("when_not_to_use") or [],
        "publisher_kind": pkg.get("publisher_kind"),
        "category": pkg.get("category"),
        "tags": pkg.get("tags") or [],
        "owner_name": pkg.get("owner_name"),
        "owner_team": pkg.get("owner_team"),
        "example_questions": pkg.get("example_questions") or [],
        "tables": tables,
        "effective_requirement": "required" if effective_required else "available",
        "in_stack": in_stack,
        "materialized": materialized,
        "deliverable": (pkg.get("status") or "prod") not in UNDELIVERABLE_STATUSES,
        "total_size_bytes": total_size,
        "badges": badges,
        "definitions": definitions,
        "quality_report": shown_report(pkg["id"]),
        "quality_reports_shown": reports_shown(),
        "request_access": {"destination": mode} if mode != access_requests.OFF else None,
    }


@router.get("/api/data-packages/{slug}/detail", response_model=DataPackageDetail)
def view_data_package_detail(
    slug: str,
    source: str | None = Query(None, description="Originating page hint for telemetry (browse|my-stack)"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return one data package's detail: its tables, requirement, stack membership and badges."""
    repo = data_packages_repo()
    pkg = repo.get_by_slug(slug)
    if not pkg:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    require_readable_package(user, pkg, conn)
    _emit_view(event_type="data_package.view", user=user, slug=slug, source=source)
    return _package_detail(pkg, user, conn)


class DefinitionUsagePackage(BaseModel):
    slug: str
    name: str


class DefinitionUsage(BaseModel):
    usage: dict[str, list[DefinitionUsagePackage]]


@router.get(
    "/api/knowledge/definition-usage", response_model=DefinitionUsage, dependencies=[Depends(request_memo_scope)]
)
def knowledge_definition_usage(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Which readable data packages use each definition, keyed ``def:<kind>:<id>``. Emits no view events."""
    from app.instance_config import get_knowledge_enabled

    if not get_knowledge_enabled():
        raise HTTPException(status_code=404, detail="knowledge_not_enabled")
    from app.library_definitions import definition_usage

    repo = data_packages_repo()
    readable = []
    for pkg in repo.list(limit=1000):
        try:
            require_readable_package(user, pkg, conn)
        except HTTPException:
            continue
        readable.append(pkg)
    tables = repo.list_tables_for_packages([pkg["id"] for pkg in readable])
    packages = [
        {
            "slug": pkg["slug"],
            "name": pkg["name"],
            "table_names": [name for table in tables[pkg["id"]] for name in (table["name"], table["id"])],
        }
        for pkg in readable
    ]
    return {"usage": definition_usage(packages, user, conn)}


# ---------------------------------------------------------------------------
# Memory Domains — user-facing drill-down
# ---------------------------------------------------------------------------


def domain_item_audience(user, conn=None):
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.corporate_memory.delivery import audience_for
    from src.sharepoint_access.scope import read_scope_for_request

    if (
        not isinstance(user, PRINCIPAL_TYPES)
        and isinstance(user, dict)
        and user.get("id")
        and admin_reach(user["id"], conn)
        and not read_scope_for_request(user, conn).sp_active
    ):
        return None
    return audience_for(user)


def domain_detail_payload(domain_id: str, user, conn=None) -> dict | None:
    """A memory domain's detail: metadata + the active memory items in it that
    THIS caller receives. Shared by `view_memory_domain` and the Library
    `memory_domain` kind (`app/api/library.py`).

    `user` is required and positional: reaching the domain is a domain-level
    grant, and each item is still filtered by its audience (an admin sees every
    item). A restricted principal is filtered fail-closed by
    `src.corporate_memory.delivery.audience_for`.

    Returns ``None`` for an unknown id. Domain-level RBAC and the
    `memory_domain.view` telemetry stay in the route below.
    """
    from src.corporate_memory.delivery import mark_disputed
    from src.corporate_memory.domain_items import items_in_domain

    repo = memory_domains_repo()
    dom = repo.get(domain_id)
    if not dom:
        return None
    viewer = user if isinstance(user, dict) else {}
    viewer_id = viewer.get("id")
    items = [
        {
            "id": item["id"],
            "title": item.get("title"),
            "content": item.get("statement"),
            "status": item.get("status"),
            "revision": item.get("revision"),
            "scope": item.get("scope"),
            "audience": item.get("scope"),
            "disputed": bool(item.get("disputed")),
        }
        for item in mark_disputed(
            sorted(
                items_in_domain(domain_id, domain_item_audience(user, conn)),
                key=lambda item: ((item.get("title") or "").lower(), item["id"]),
            )
        )
    ]
    turn_marks.note_memory_items(items)
    requirement: Literal["available", "required"] = "available"
    in_stack = False
    if conn is not None and viewer_id:
        resolver = StackResolver(conn)
        effective_required = resolver.is_required(viewer_id, ResourceType.MEMORY_DOMAIN, dom["id"])
        requirement = "required" if effective_required else "available"
        in_stack = effective_required or user_stack_subscriptions_repo().is_subscribed(
            viewer_id, ResourceType.MEMORY_DOMAIN.value, dom["id"]
        )
    return {
        "id": dom["id"],
        "slug": dom["slug"],
        "name": dom["name"],
        "description": dom.get("description"),
        "icon": dom.get("icon"),
        "color": dom.get("color"),
        "requirement": requirement,
        "in_stack": in_stack,
        "in_stack_is_local": get_stack_auto_membership(),
        "items": items,
    }


@router.get("/api/memory/domains/{slug}", response_model=MemoryDomainDetailResponse)
async def view_memory_domain(
    slug: str,
    source: str | None = Query(None, description="Originating page hint for telemetry (browse|my-stack)"),
    track: bool = Query(True, description="False for an access check that is not a visit, so no view is recorded"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Detail view of a memory domain with the active memory items the caller
    receives. `_require_access` decides whether the caller may see the domain;
    `domain_detail_payload` then filters its items by audience."""
    repo = memory_domains_repo()
    dom = repo.get_by_slug(slug)
    if not dom:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    _require_access(user, ResourceType.MEMORY_DOMAIN, dom["id"], conn, slug)
    if track:
        _emit_view(event_type="memory_domain.view", user=user, slug=slug, source=source)
    payload = domain_detail_payload(dom["id"], user, conn)
    if payload is None:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    return payload


class MemoryOverviewEntry(BaseModel):
    id: str
    slug: str
    name: str | None = None
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    status: str | None = None
    requirement: Literal["available", "required"]
    in_stack: bool
    in_stack_is_local: bool
    items_count: int


class MemoryOverviewResponse(BaseModel):
    entries: list[MemoryOverviewEntry]
    stack_entries: list[MemoryOverviewEntry]


def memory_overview_payload(user: dict, conn) -> dict:
    from src.corporate_memory.domain_items import counts_by_domain

    resolver = StackResolver(conn)
    domains_repo = memory_domains_repo()
    counts = counts_by_domain(domain_item_audience(user, conn))
    dom_meta: dict[str, dict] = {
        d["id"]: {"items_count": counts.get(d["id"], 0), "slug": d["slug"]} for d in domains_repo.list(limit=10000)
    }

    is_admin_view = admin_reach(user["id"], conn)
    auto_membership = get_stack_auto_membership()
    if is_admin_view and not auto_membership:
        browse_entries = resolver.browse_admin(user["id"], ResourceType.MEMORY_DOMAIN)
    else:
        browse_entries = resolver.browse(user["id"], ResourceType.MEMORY_DOMAIN)
    stack_entries = resolver.stack(user["id"], ResourceType.MEMORY_DOMAIN)

    def _req_first_key(e):
        return (0 if e.requirement == "required" else 1, e.name or "")

    browse_entries = sorted(browse_entries, key=_req_first_key)
    if auto_membership:
        stack_entries = sorted(stack_entries, key=_req_first_key)

    addable_entries = [e for e in browse_entries if not e.in_stack] if auto_membership else browse_entries

    def _has_content(e) -> bool:
        meta = dom_meta.get(e.id, {})
        return meta.get("items_count", 0) > 0 or e.requirement == "required"

    def _adapt(e) -> dict:
        meta = dom_meta.get(e.id, {})
        return {
            "id": e.id,
            "slug": meta.get("slug") or e.id,
            "name": e.name,
            "description": e.description,
            "icon": e.icon,
            "color": e.color,
            "status": getattr(e, "status", None) or "prod",
            "requirement": e.requirement,
            "in_stack": getattr(e, "materialized", False),
            "in_stack_is_local": auto_membership,
            "items_count": meta.get("items_count", 0),
        }

    entries = [_adapt(e) for e in addable_entries if _has_content(e)]
    stack_entries_adapted = [_adapt(e) for e in stack_entries if _has_content(e)]

    return {
        "entries": entries,
        "stack_entries": stack_entries_adapted,
    }


@router.get("/api/memory/overview", response_model=MemoryOverviewResponse)
async def memory_overview(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Browse/Yours memory-domain overview: the caller's browsable and stacked
    memory domains with the number of active items each holds for them.

    Scoped per caller by `StackResolver` (group grants only, admin
    god-mode inside it) — the only gate is authentication, same as
    `GET /api/stack`.
    """
    return memory_overview_payload(user, conn)
