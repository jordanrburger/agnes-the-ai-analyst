"""Corporate memory endpoints — domain catalog, delivery bundle, detection-run ledger."""

import logging

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.auth.access import can_access, can_access_session, require_admin
from app.auth.dependencies import _get_db, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import identity_for_audit, log_safe
from src.repositories import memory_domains_repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memory", tags=["memory"])

BUNDLE_TOKEN_BUDGET = 6000


class MemoryDomainOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    icon: str | None = None
    color: str | None = None


class MemoryDomainListResponse(BaseModel):
    domains: list[MemoryDomainOut]


@router.get("/domains", response_model=MemoryDomainListResponse)
async def list_memory_domains(
    user: dict = Depends(get_current_user),
):
    """List all memory domains for pickers and dropdowns.

    Returns every row in ``memory_domains``. Authenticated users only — the
    domain catalog is non-sensitive metadata.
    """
    domains = memory_domains_repo().list()
    return {
        "domains": [
            {
                "id": d["id"],
                "slug": d["slug"],
                "name": d["name"],
                "description": d["description"],
                "icon": d["icon"],
                "color": d["color"],
            }
            for d in domains
        ]
    }


@router.get("/admin/detection-runs")
async def admin_detection_runs(
    page: int = 1,
    per_page: int = 20,
    user: dict = Depends(require_admin),
):
    """Recent corporate-memory detection runs (issue #1971 Part 3), newest
    first.

    PG-only: ``memory_detection_runs_repo()`` raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance, translated to a
    typed ``501`` by the app-wide handler in ``app/main.py``.
    """
    from src.repositories import memory_detection_runs_repo

    page = max(page, 1)
    per_page = max(1, min(per_page, 100))
    offset = (page - 1) * per_page
    repo = memory_detection_runs_repo()
    runs = repo.list_recent(limit=per_page, offset=offset)
    return {
        "runs": runs,
        "total": repo.count(),
        "page": page,
        "per_page": per_page,
    }


def _build_per_domain_markdown(slug: str, user: dict, conn: duckdb.DuckDBPyConnection) -> Response:
    from src.corporate_memory.delivery import audience_for, delivery_enabled, domain_bundle, render_domain_bundle

    dom = memory_domains_repo().get_by_slug(slug)
    if not dom:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    if isinstance(user, PRINCIPAL_TYPES):
        allowed = can_access_session(user, "memory_domain", dom["id"])
    else:
        allowed = can_access(user["id"], "memory_domain", dom["id"], conn)
    if not allowed:
        raise HTTPException(status_code=403, detail="no_grant")

    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="memory.bundle_download",
        resource=f"memory_domain:{dom['id']}",
        params={"slug": slug},
    )
    if delivery_enabled():
        body, _items = domain_bundle(audience_for(user), dom)
    else:
        body = render_domain_bundle(dom, [])
    return Response(content=body, media_type="text/markdown; charset=utf-8")


def build_agent_bundle(user, conn=None, *, now=None, delivery=None) -> dict:
    """The token-budgeted bundle of memory items this caller receives.

    The whole of ``GET /api/memory/bundle``'s selection, lifted out of the
    route so a server-side caller (the chat sandbox's ``km_*.md``, the engine
    workspace tarball) computes the same answer without an HTTP round trip.
    Empty while ``corporate_memory_v2`` is off or on the DuckDB backend.
    """
    from src.corporate_memory.delivery import agent_bundle, delivery_enabled

    if delivery_enabled():
        return agent_bundle(user, budget_tokens=BUNDLE_TOKEN_BUDGET, now=now, delivery=delivery)
    return {"mandatory": [], "approved": [], "token_estimate": 0, "token_budget": BUNDLE_TOKEN_BUDGET}


@router.get("/bundle")
async def get_bundle(
    domain: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Token-budgeted bundle of memory items for AI agent injection.

    Every active memory item in the caller's audience and granted domains, the
    ranked core set within the token budget (``approved``; ``mandatory`` is
    always empty and kept for older clients). Empty while
    ``corporate_memory_v2`` is off.

    With ``?domain=<slug>`` the response is ``text/markdown``: the
    deterministic per-domain bundle ``agnes pull`` writes to
    ``~/.claude/memory/<slug>/bundle.md``, whose md5 the sync manifest
    carries. RBAC: the caller must have a ``MEMORY_DOMAIN`` grant on the
    domain (admins bypass per ``can_access``).
    """
    if domain:
        return _build_per_domain_markdown(domain, user, conn)

    bundle = build_agent_bundle(user, conn)

    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="memory.bundle_download",
        resource="memory:bundle",
        params={"mandatory_count": len(bundle["mandatory"]), "approved_count": len(bundle["approved"])},
    )
    return bundle
