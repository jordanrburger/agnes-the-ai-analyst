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

from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from src.audit_helpers import identity_for_audit, log_safe
from src.db_pg import get_engine
from src.repositories import graph_alias_provenance_repo, graph_merge_repo, graph_repo
from src.repositories.graph_merge_pg import MergeLogEntryNotFound, MergeRefused
from src.repositories.graph_pg import SubjectNotFound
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


MAX_MERGES_PER_REQUEST = 100


def require_graph_merge_tools() -> None:
    from app.switches import switch_value

    if not switch_value("graph_merge_tools"):
        raise HTTPException(status_code=404, detail="Not Found")


def _extraction_in_flight() -> Optional[Dict[str, str]]:
    from connectors.sharepoint.facts_exclusions import PruneRefused, _refuse_while_extracting
    from src.repositories import source_connections_repo

    for connection in source_connections_repo().list(source_type="sharepoint"):
        try:
            _refuse_while_extracting(str(connection.get("id")))
        except PruneRefused as exc:
            return {"reason": exc.error, "message": exc.message}
    return None


class MergeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_id: str
    merged_id: str
    allow_disjoint: bool = False
    drop_internal_edges: bool = False


class MergeApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merges: List[MergeEntry] = Field(max_length=MAX_MERGES_PER_REQUEST)
    dry_run: bool = False


class SeparateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    aliases: List[str] = Field(min_length=1, max_length=100)
    claim_ids: Optional[List[str]] = Field(default=None, max_length=5000)
    file_glob: Optional[str] = Field(default=None, max_length=1000)
    dry_run: bool = False


@router.post("/merges/apply", dependencies=[Depends(require_admin), Depends(require_graph_merge_tools)])
def graph_merges_apply(body: MergeApplyRequest, user: dict = Depends(require_admin)) -> dict:
    """Apply a reviewed list of Node merges, each in its own transaction.

    Safe to stop and re-run: a merge already applied is skipped. A merge is
    refused when the Nodes differ in type, their evidence sits in disjoint
    collections without `allow_disjoint`, they carry different corrections, or
    a relationship links them without `drop_internal_edges`. `dry_run` runs the
    same checks and returns the same per-merge counts, then writes nothing.
    A real run answers `409` while a facts-extraction pass or submitted batch
    is in flight; a dry run reports it as `extraction_in_flight`.
    """
    in_flight = _extraction_in_flight()
    if in_flight and not body.dry_run:
        raise HTTPException(status_code=409, detail=in_flight)
    user_id, _email = identity_for_audit(user)
    result = graph_merge_repo().apply_merges(
        [entry.model_dump() for entry in body.merges], applied_by=user_id, dry_run=body.dry_run
    )
    log_safe(
        user_id=user_id,
        action="graph.merge.apply",
        params={"dry_run": body.dry_run, **result["totals"]},
    )
    return {**result, "extraction_in_flight": in_flight}


@router.get("/merges", dependencies=[Depends(require_admin), Depends(require_graph_merge_tools)])
def graph_merges_list(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[int] = Query(default=None, ge=1),
    _user: dict = Depends(require_admin),
) -> dict:
    """List past merges and separations, newest first, with what each moved."""
    return graph_merge_repo().list_entries(limit=limit, before_seq=cursor)


@router.post("/merges/{merge_id}/undo", dependencies=[Depends(require_admin), Depends(require_graph_merge_tools)])
def graph_merges_undo(merge_id: str, user: dict = Depends(require_admin)) -> dict:
    """Undo one merge or separation.

    A merged Node comes back under a new id, because Node ids are never reused.
    Undo the newest change to a Node first; an older one answers `409` and
    names it. Evidence whose document has since been removed or replaced cannot
    come back and is counted as gone.
    """
    in_flight = _extraction_in_flight()
    if in_flight:
        raise HTTPException(status_code=409, detail=in_flight)
    user_id, _email = identity_for_audit(user)
    try:
        return graph_merge_repo().undo(merge_id, undone_by=user_id)
    except MergeLogEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Merge not found") from exc
    except MergeRefused as exc:
        raise HTTPException(status_code=409, detail={"reason": exc.reason, "message": exc.message, **exc.detail}) from exc
    except SubjectNotFound as exc:
        raise HTTPException(
            status_code=409,
            detail={"reason": "node_not_found", "message": f"Node {exc} no longer exists, so this cannot be undone."},
        ) from exc


@router.post("/nodes/{node_id}/separate", dependencies=[Depends(require_admin), Depends(require_graph_merge_tools)])
def graph_node_separate(node_id: str, body: SeparateRequest, user: dict = Depends(require_admin)) -> dict:
    """Move chosen claims and aliases off a Node onto a new one.

    Choose claims by `claim_ids` or by `file_glob`, matched against each
    document's path and file name. Claims on the Node's edges cannot be divided
    automatically: they stay on the original and are reported as
    `edge_claims_left`. Undo it through the same merge log.
    """
    in_flight = _extraction_in_flight()
    if in_flight and not body.dry_run:
        raise HTTPException(status_code=409, detail=in_flight)
    user_id, _email = identity_for_audit(user)
    try:
        result = graph_merge_repo().separate(
            node_id=node_id,
            separated_by=user_id,
            aliases=body.aliases,
            claim_ids=body.claim_ids,
            file_glob=body.file_glob,
            dry_run=body.dry_run,
        )
    except MergeRefused as exc:
        raise HTTPException(status_code=409, detail={"reason": exc.reason, "message": exc.message, **exc.detail}) from exc
    except SubjectNotFound as exc:
        raise HTTPException(status_code=404, detail="Node not found") from exc
    if body.dry_run:
        log_safe(
            user_id=user_id,
            action="graph.node.separate",
            resource=f"fact/{node_id}",
            params={"dry_run": True, "claims_moved": result["claims_moved"]},
        )
    return {**result, "extraction_in_flight": in_flight}
