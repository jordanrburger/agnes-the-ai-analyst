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
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.table_docs import TableGotcha, normalize_gotchas, normalize_platforms
from app.auth.access import _allowed_ids_for_user, can_access, is_unrestricted_admin, is_user_admin
from app.auth.dependencies import _get_db, get_current_user
from app.instance_config import get_stack_auto_membership
from app.resource_types import ResourceType
from app.services.stack_resolver import UNDELIVERABLE_STATUSES, StackResolver
from src.rbac import get_accessible_ids
from src.repositories import (
    data_packages_repo,
    knowledge_repo,
    memory_domains_repo,
    sync_state_repo,
    table_registry_repo,
    usage_repo,
    user_stack_subscriptions_repo,
)
from src.sync_state_key import sync_state_row_for_registry_row

logger = logging.getLogger(__name__)

router = APIRouter(tags=["stack-views"])


class MemoryItemFollowUp(BaseModel):
    text: str
    applies_to: list[str] = []
    source: str | None = None


class MemoryItemContributor(BaseModel):
    name: str
    initials: str


class MemoryDomainItemSummary(BaseModel):
    id: str
    title: str | None = None
    content: str | None = None
    status: str | None = None
    is_required: bool
    category: str | None = None
    source_type: str | None = None
    confidence: float | None = None
    tags: list[str] = []
    upvotes: int = 0
    downvotes: int = 0
    dismissed_by_me: bool = False
    contributors: list[MemoryItemContributor] = []
    follow_ups: list[MemoryItemFollowUp] = []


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
    required_count: int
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


def _require_access(user: dict, rt: ResourceType, resource_id: str, conn) -> None:
    if is_user_admin(user["id"], conn):
        return
    if not can_access(user["id"], rt.value, resource_id, conn):
        raise HTTPException(
            status_code=403,
            detail=f"access_denied:{rt.value}:{resource_id}",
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
    tables = repo.list_tables(pkg_id)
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
        raise HTTPException(status_code=403, detail=f"not_shared:data package:{pkg['name']}")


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
    payload = package_detail_payload(pkg["id"])
    if payload is None:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    return payload


class DataPackageDetailTable(BaseModel):
    id: str
    name: str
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


def _package_detail(pkg: dict, user: dict, conn) -> DataPackageDetail:
    effective_required, in_stack, materialized = package_stack_state(user, pkg["id"], conn)

    pkg_repo = data_packages_repo()
    table_rows = pkg_repo.list_tables(pkg["id"])
    table_repo = table_registry_repo()
    sync_states = {s["table_id"]: s for s in sync_state_repo().get_all_states()}
    tables = []
    for tr in table_rows:
        full = table_repo.get(tr["id"]) or {}
        st = sync_state_row_for_registry_row(full or tr, sync_states) or {}
        size = st.get("file_size_bytes") or 0
        last_sync = st.get("last_sync")
        tables.append(
            {
                "id": tr["id"],
                "name": tr["name"],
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
            }
        )

    badges: list[str] = []
    created_at = pkg.get("created_at")
    if isinstance(created_at, datetime):
        ts = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
        if (datetime.now(UTC) - ts) < timedelta(days=30):
            badges.append("new")

    total_size = sum(t["size_bytes"] for t in tables)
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


# ---------------------------------------------------------------------------
# Memory Domains — user-facing drill-down
# ---------------------------------------------------------------------------


def _contributor_avatars(source_user: str | None) -> list[dict]:
    su = (source_user or "").strip()
    if not su:
        return []
    name = su.split("@", 1)[0]
    parts = [p for p in name.replace(".", " ").replace("_", " ").split() if p]
    if len(parts) >= 2:
        initials = (parts[0][0] + parts[1][0]).upper()
    elif parts:
        initials = parts[0][:2].upper()
    else:
        initials = name[:2].upper()
    return [{"name": name, "initials": initials}]


def _required_then_newest(item: dict) -> tuple[bool, float]:
    created_at = item.get("created_at")
    newest = created_at.timestamp() if isinstance(created_at, datetime) else 0.0
    return (not item.get("is_required"), -newest)


def domain_detail_payload(domain_id: str, user, conn=None) -> dict | None:
    """A memory domain's detail: metadata + the tagged items THIS caller may
    see, hydrated through the knowledge repo. Extracted from
    `view_memory_domain` so a second reader (the Library `memory_domain`
    kind, `app/api/library.py`) shares this exact projection instead of
    re-deriving a narrower one (task-3-review I-3/M-1).

    `user` is REQUIRED — positional, so no caller can forget it (Devin
    Review on #2529, round 9, security): reaching the domain is a
    DOMAIN-level grant, but a personal knowledge item inside it belongs to
    its contributor, and this payload used to hand every tagged item to
    anyone who could see the domain at all. The per-item rule is not
    re-implemented here: `app.api.memory._can_view_item` (with
    `_is_privileged_viewer`) is the ONE definition `/api/memory`'s own
    browse applies, and it is applied here too, so the two readers cannot
    drift.

    A RESTRICTED principal (co-session, agent-session, data-app viewer) is
    handled fail-closed: it is never a privileged viewer, and it carries no
    contributor identity to match, so it sees only non-personal items.

    Returns ``None`` for an unknown id. Domain-level RBAC and the
    `memory_domain.view` telemetry stay in the route below — see
    `package_detail_payload`'s docstring above for why a second,
    already-authorized caller must not inherit either.
    """
    from app.api.memory import _attach_follow_ups, _can_view_item, _is_privileged_viewer

    repo = memory_domains_repo()
    dom = repo.get(domain_id)
    if not dom:
        return None
    viewer = user if isinstance(user, dict) else {}
    viewer_id = viewer.get("id")
    is_priv = bool(_is_privileged_viewer(user, conn))
    item_summaries = repo.list_items_of_domain(domain_id, limit=10000)
    knowledge = knowledge_repo()
    dismissed_set = set(knowledge.list_dismissed_ids(viewer_id)) if viewer_id else set()
    raw_items: list[dict] = []
    for s in item_summaries:
        item = knowledge.get_by_id(s["id"])
        if not item:
            continue
        if not _can_view_item(viewer, item, is_priv):
            continue
        raw_items.append(item)
    raw_items.sort(key=_required_then_newest)
    _attach_follow_ups(raw_items, include_evidence=False)
    required_count = sum(1 for item in raw_items if item.get("is_required"))
    items: list[dict] = []
    for item in raw_items:
        votes = knowledge.get_votes(item["id"])
        items.append(
            {
                "id": item["id"],
                "title": item.get("title"),
                "content": item.get("content"),
                "status": item.get("status"),
                "is_required": bool(item.get("is_required")),
                "category": item.get("category"),
                "source_type": item.get("source_type"),
                "confidence": item.get("confidence"),
                "tags": item.get("tags") or [],
                "upvotes": votes["upvotes"],
                "downvotes": votes["downvotes"],
                "dismissed_by_me": item["id"] in dismissed_set,
                "contributors": _contributor_avatars(item.get("source_user")),
                "follow_ups": [
                    {
                        "text": f["text"],
                        "applies_to": f.get("applies_to") or [],
                        "source": f.get("source"),
                    }
                    for f in item.get("follow_ups") or []
                ],
            }
        )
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
        "required_count": required_count,
        "items": items,
    }


@router.get("/api/memory/domains/{slug}", response_model=MemoryDomainDetailResponse)
async def view_memory_domain(
    slug: str,
    source: str | None = Query(None, description="Originating page hint for telemetry (browse|my-stack)"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Public-ish detail view of a memory domain with its items.

    TWO gates, both required. `_require_access` below decides whether this
    caller may see the DOMAIN at all; `domain_detail_payload` then filters
    the items inside it with the same per-item rule `/api/memory`'s browse
    applies (`app.api.memory._can_view_item`), so a personal item stays with
    its contributor even inside a domain the caller can reach. Both callers
    of that payload — this route and `GET /api/library/memory_domain/{id}`
    — pass their caller, which is why the argument is positional (Devin
    Review on #2529, round 9: the payload used to take no `user` and filter
    nothing, and the Library route turned that into a second way to read
    restricted knowledge).
    """
    repo = memory_domains_repo()
    dom = repo.get_by_slug(slug)
    if not dom:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    _require_access(user, ResourceType.MEMORY_DOMAIN, dom["id"], conn)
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
    required_count: int


class MemoryOverviewResponse(BaseModel):
    entries: list[MemoryOverviewEntry]
    stack_entries: list[MemoryOverviewEntry]
    pending_review_count: int


def memory_overview_payload(user: dict, conn) -> dict:
    from app.api.memory import _is_privileged_viewer

    resolver = StackResolver(conn)
    domains_repo = memory_domains_repo()
    knowledge = knowledge_repo()

    viewer = user if isinstance(user, dict) else {}
    counts = domains_repo.count_items_by_domain(
        privileged=bool(_is_privileged_viewer(user, conn)),
        viewer_email=viewer.get("email"),
    )
    dom_meta: dict[str, dict] = {}
    for d in domains_repo.list(limit=10000):
        items_count, required_count = counts.get(d["id"], (0, 0))
        dom_meta[d["id"]] = {
            "items_count": items_count,
            "required_count": required_count,
            "slug": d["slug"],
        }

    is_admin_view = is_user_admin(user["id"], conn)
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
            "required_count": meta.get("required_count", 0),
        }

    entries = [_adapt(e) for e in addable_entries if _has_content(e)]
    stack_entries_adapted = [_adapt(e) for e in stack_entries if _has_content(e)]

    pending_count = 0
    if is_admin_view:
        try:
            pending_count = knowledge.count_items(statuses=["pending"])
        except Exception:
            pending_count = 0

    return {
        "entries": entries,
        "stack_entries": stack_entries_adapted,
        "pending_review_count": pending_count,
    }


@router.get("/api/memory/overview", response_model=MemoryOverviewResponse)
async def memory_overview(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Browse/Yours memory-domain overview behind the `/corporate-memory`
    SPA page (issue #3132): the same domain lists and admin pending-review
    count the Jinja page computes, as JSON.

    Scoped per caller by `StackResolver` (group grants only, admin
    god-mode inside it) — the only gate is authentication, same as
    `GET /api/stack`.
    """
    return memory_overview_payload(user, conn)
