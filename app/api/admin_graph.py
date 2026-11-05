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

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.auth.access import require_admin
from app.auth.dependencies import is_agent_surface_credential, refuse_agent_surface_credential
from src.audit_helpers import identity_for_audit, log_safe
from src.db_pg import get_engine
from src.record_route import (
    RECORD_KINDS,
    RecordReconcileBusy,
    RecordRouteOff,
    RecordSwitchOn,
    remove_records,
    run_reconcile,
)
from src.repositories import graph_alias_provenance_repo, graph_repo, source_anchors_repo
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


class RecordReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Optional[str] = None
    allow_large_delete: bool = False

    @model_validator(mode="after")
    def _large_delete_names_one_kind(self) -> "RecordReconcileRequest":
        if self.kind is not None and self.kind not in RECORD_KINDS:
            raise ValueError(f"kind must be one of {', '.join(RECORD_KINDS)}")
        if self.allow_large_delete and self.kind is None:
            raise ValueError("allow_large_delete needs kind, so one source kind is chosen on purpose")
        return self


class RecordKindReport(BaseModel):
    kind: str
    status: str
    created: int
    updated: int
    unchanged: int
    deleted: int
    errors: int
    below_floor: int
    would_delete: Optional[int] = None
    anchors: Optional[int] = None


class RecordReconcileResult(BaseModel):
    status: str
    kinds: List[RecordKindReport]
    orphans_deleted: int


@router.post("/records/reconcile", response_model=RecordReconcileResult)
def graph_records_reconcile(
    request: Request,
    body: Optional[RecordReconcileRequest] = None,
    user: dict = Depends(require_admin),
) -> RecordReconcileResult:
    """Run the record route's sweep now and report it per source kind. The
    hourly job never takes ``allow_large_delete``: only this route does, and it
    refuses a credential an agent carries."""
    payload = body or RecordReconcileRequest()
    user_id, _email = identity_for_audit(user)
    audit = {"kind": payload.kind, "allow_large_delete": payload.allow_large_delete}
    if is_agent_surface_credential(request):
        log_safe(user_id=user_id, action="graph.records.reconcile", params=audit, result="error.agent_credential")
    refuse_agent_surface_credential(request)
    source_anchors_repo()
    kinds = (payload.kind,) if payload.kind else RECORD_KINDS
    try:
        result = run_reconcile(kinds=kinds, allow_large_delete=payload.allow_large_delete)
    except RecordRouteOff:
        log_safe(user_id=user_id, action="graph.records.reconcile", params=audit, result="error.off")
        raise HTTPException(
            status_code=409,
            detail={
                "code": "record_route_off",
                "hint": "Turn on graph.record_route and graph.source_anchors; document mode keeps this off.",
            },
        )
    except RecordReconcileBusy:
        log_safe(user_id=user_id, action="graph.records.reconcile", params=audit, result="error.in_progress")
        raise HTTPException(
            status_code=409,
            detail={"code": "record_reconcile_in_progress", "hint": "A sweep is running. Try again when it ends."},
        )
    log_safe(
        user_id=user_id,
        action="graph.records.reconcile",
        params={**audit, "kinds": result["kinds"], "orphans_deleted": result["orphans_deleted"]},
    )
    return RecordReconcileResult(**result)


class RecordRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["skill", "memory"]


class RecordRemoveResult(BaseModel):
    kind: str
    anchors_removed: int
    collection_removed: bool
    orphans_deleted: int


def _source_anchors_on_this_backend() -> None:
    source_anchors_repo()


@router.post("/records/remove", response_model=RecordRemoveResult)
def graph_records_remove(
    request: Request,
    body: RecordRemoveRequest,
    user: dict = Depends(require_admin),
    _backend: None = Depends(_source_anchors_on_this_backend),
) -> RecordRemoveResult:
    """Remove every Source Record of one kind and its hidden collection, so an admin's reads return to the fast
    path after `graph.record_skills_memory` is turned off. Refuses while that switch is on, because a sweep would
    write them back. Running it again changes nothing. Refuses a chat or MCP connector token."""
    user_id, _email = identity_for_audit(user)
    audit = {"kind": body.kind}
    if is_agent_surface_credential(request):
        log_safe(user_id=user_id, action="graph.records.remove", params=audit, result="error.agent_credential")
    refuse_agent_surface_credential(request)
    try:
        result = remove_records(body.kind)
    except RecordSwitchOn:
        log_safe(user_id=user_id, action="graph.records.remove", params=audit, result="error.switch_on")
        raise HTTPException(
            status_code=409,
            detail={
                "code": "record_switch_on",
                "hint": "Turn off graph.record_skills_memory first, or the next sweep writes these back.",
            },
        )
    except RecordReconcileBusy:
        log_safe(user_id=user_id, action="graph.records.remove", params=audit, result="error.in_progress")
        raise HTTPException(
            status_code=409,
            detail={"code": "record_reconcile_in_progress", "hint": "A sweep is running. Try again when it ends."},
        )
    log_safe(user_id=user_id, action="graph.records.remove", params=result)
    return RecordRemoveResult(**result)
