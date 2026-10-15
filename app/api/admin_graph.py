"""Admin maintenance for the fact-graph collection-stats summary (TCRD-296
synthesis E.21) — see ``src/repositories/graph_pg.py``'s "Collection stats
summary" section for the maintenance contract.

- ``POST /api/admin/graph/stats/rebuild`` — recompute
  `graph_collection_stats`/`node_collection_membership`/
  `edge_collection_membership` from `claims`. The one-time backfill an
  operator runs after the migration that creates these tables (which does
  NOT backfill them itself), and the general-purpose repair for "the
  summary looks stale" on any live instance.
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from src.audit_helpers import identity_for_audit, log_safe
from src.db_pg import get_engine
from src.repositories import graph_alias_provenance_repo, graph_repo
from src.sharepoint_access import acl_facets

router = APIRouter(prefix="/api/admin/graph", tags=["admin"])


class StatsRebuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Omit (or send ``null``) to rebuild every collection that currently
    #: carries at least one claim — the full backfill. A non-empty list
    #: scopes the rebuild to exactly those collections (the targeted
    #: repair for "this one collection's numbers look wrong").
    corpus_ids: Optional[List[str]] = Field(default=None)


@router.post("/stats/rebuild")
def facts_stats_rebuild(
    body: Optional[StatsRebuildRequest] = None,
    user: dict = Depends(require_admin),
) -> dict:
    """Recompute the collection-stats summary from `claims` — bounded PER
    COLLECTION (see `GraphPgRepository.rebuild_collection_stats`'s
    docstring), so this is safe to run on a live, multi-million-claim
    instance. Also recomputes the per-ACL-set membership that SharePoint
    document mode reads for Library facets. Response:
    ``{"collections_rebuilt": n, "acl_membership_collections_rebuilt": m}``.
    """
    corpus_ids = body.corpus_ids if body else None
    result = graph_repo().rebuild_collection_stats(corpus_ids=corpus_ids)
    acl = acl_facets.rebuild(get_engine(), corpus_ids)
    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="graph.stats.rebuild",
        params={
            "collections_rebuilt": result["collections_rebuilt"],
            "acl_membership_collections_rebuilt": acl["collections_rebuilt"],
            "scoped": corpus_ids is not None,
        },
    )
    return {**result, "acl_membership_collections_rebuilt": acl["collections_rebuilt"]}


# Retired `/api/admin/facts/*` path — one release of grace, same rationale as
# `app/api/graph.py`'s `legacy_router`, which documents it in full.
legacy_router = APIRouter(prefix="/api/admin/facts", tags=["admin"], include_in_schema=False)

for _route in list(router.routes):
    legacy_router.add_api_route(
        _route.path[len("/api/admin/graph") :] or "/",
        _route.endpoint,
        methods=sorted(_route.methods),
        response_model=_route.response_model,
        status_code=_route.status_code,
        name=f"legacy_{_route.name}",
        include_in_schema=False,
    )
del _route


class AliasProvenanceRebuildRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    corpus_ids: Optional[List[str]] = Field(default=None)
    dry_run: bool = False


class AliasProvenanceRebuildResult(BaseModel):
    collections: int
    rows_written: int
    unresolved: int
    dry_run: bool


@router.post("/alias-provenance/rebuild", response_model=AliasProvenanceRebuildResult)
def alias_provenance_rebuild(
    body: Optional[AliasProvenanceRebuildRequest] = None,
    user: dict = Depends(require_admin),
) -> AliasProvenanceRebuildResult:
    """Record which document each fact-graph alias came from, for aliases written before
    alias provenance was kept per document. An alias is attributed to a document when it is
    the only alias of the entity that the document's collection established and every alias
    of the entity has a recorded collection; the rest are counted as ``unresolved``. Writes only the per-document provenance table, so it changes
    nothing a reader sees under the Collection model. ``dry_run`` counts without writing.
    Response: ``{"collections": n, "rows_written": n, "unresolved": n, "dry_run": bool}``.
    """
    request = body or AliasProvenanceRebuildRequest()
    result = graph_alias_provenance_repo().rebuild(request.corpus_ids, dry_run=request.dry_run)
    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="graph.alias_provenance.rebuild",
        params={
            "collections": result["collections"],
            "rows_written": result["rows_written"],
            "unresolved": result["unresolved"],
            "scoped": request.corpus_ids is not None,
            "dry_run": request.dry_run,
        },
    )
    return AliasProvenanceRebuildResult(**result)
