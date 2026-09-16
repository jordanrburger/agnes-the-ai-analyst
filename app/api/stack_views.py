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

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.access import can_access, is_user_admin
from app.auth.dependencies import _get_db, get_current_user
from app.resource_types import ResourceType
from src.repositories import (
    data_packages_repo,
    knowledge_repo,
    memory_domains_repo,
    usage_repo,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["stack-views"])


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
    _require_access(user, ResourceType.DATA_PACKAGE, pkg["id"], conn)
    _emit_view(event_type="data_package.view", user=user, slug=slug, source=source)
    payload = package_detail_payload(pkg["id"])
    if payload is None:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    return payload


# ---------------------------------------------------------------------------
# Memory Domains — user-facing drill-down
# ---------------------------------------------------------------------------


def domain_detail_payload(domain_id: str) -> dict | None:
    """A memory domain's detail: metadata + its tagged items, hydrated
    through the knowledge repo. Extracted from `view_memory_domain` so a
    second reader (the Library `memory_domain` kind, `app/api/library.py`)
    shares this exact projection instead of re-deriving a narrower one
    (task-3-review I-3/M-1 — the earlier `app.api.memory_domains.
    domain_detail_payload` returned the raw junction projection and is
    deleted in favour of this one).

    Returns ``None`` for an unknown id. RBAC and the `memory_domain.view`
    telemetry stay in the route below — see `package_detail_payload`'s
    docstring above for why a second, already-authorized caller must not
    inherit either.
    """
    repo = memory_domains_repo()
    dom = repo.get(domain_id)
    if not dom:
        return None
    item_summaries = repo.list_items_of_domain(domain_id, limit=1000)
    # Hydrate item titles + is_required from the knowledge repo for the
    # drill-down — the junction's projection is intentionally minimal.
    knowledge = knowledge_repo()
    items: list = []
    for s in item_summaries:
        item = knowledge.get_by_id(s["id"])
        if not item:
            continue
        items.append(
            {
                "id": item["id"],
                "title": item.get("title"),
                "content": item.get("content"),
                "status": item.get("status"),
                "is_required": bool(item.get("is_required")),
                "category": item.get("category"),
            }
        )
    return {
        "id": dom["id"],
        "slug": dom["slug"],
        "name": dom["name"],
        "description": dom.get("description"),
        "icon": dom.get("icon"),
        "color": dom.get("color"),
        "items": items,
    }


@router.get("/api/memory/domains/{slug}")
async def view_memory_domain(
    slug: str,
    source: str | None = Query(None, description="Originating page hint for telemetry (browse|my-stack)"),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Public-ish detail view of a memory domain with its items.

    Gated at the DOMAIN level only: `_require_access` below is the whole
    visibility check, and `domain_detail_payload` (task-13 final-review M-7
    — this docstring previously and inaccurately claimed the items list
    itself was filtered per caller, "mirroring `/api/memory` browse"; it
    takes no `user` and filters nothing) returns every item tagged into the
    domain to any caller who can see the domain at all. `GET /api/library/
    memory_domain/{id}` (`app/api/library.py`) is a second caller of the
    same unfiltered payload, so this is not a per-route regression to fix
    here — it is the existing, shared contract of `domain_detail_payload`.
    """
    repo = memory_domains_repo()
    dom = repo.get_by_slug(slug)
    if not dom:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    _require_access(user, ResourceType.MEMORY_DOMAIN, dom["id"], conn)
    _emit_view(event_type="memory_domain.view", user=user, slug=slug, source=source)
    payload = domain_detail_payload(dom["id"])
    if payload is None:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    return payload
