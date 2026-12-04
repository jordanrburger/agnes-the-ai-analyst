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

from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.auth.access import require_admin, require_admin_all_surface
from app.auth.dependencies import is_agent_surface_credential, refuse_agent_surface_credential
from src.audit_helpers import identity_for_audit, log_safe
from src.db_pg import get_engine
from src.record_route import (
    RECORD_KINDS,
    RecordReconcileBusy,
    RecordRouteOff,
    RecordSwitchOn,
    organisation_review,
    remove_records,
    run_reconcile,
)
from src.repositories import graph_alias_provenance_repo, graph_merge_repo, graph_repo, source_anchors_repo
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


class CollectionExtractJob(BaseModel):
    job_id: str
    status: str


class CollectionExtractResult(CollectionExtractJob):
    jobs: List[CollectionExtractJob]


@router.post(
    "/collections/{collection_id}/extract",
    status_code=202,
    response_model=CollectionExtractResult,
    dependencies=[Depends(require_admin), Depends(refuse_agent_surface_credential)],
)
def graph_collection_extract(
    collection_id: str, user: dict = Depends(require_admin_all_surface)
) -> CollectionExtractResult:
    from app.api.facts_run_options import facts_run_plan
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes
    from src.facts.collection_scope import ledger_key, requires_reader_scope
    from src.repositories import file_corpora_repo, use_pg
    from src.sharepoint_access.connection_removal import collection_routed

    if not use_pg():
        raise HTTPException(status_code=501, detail="requires_postgres_backend")
    if file_corpora_repo().get(collection_id) is None:
        raise HTTPException(status_code=404, detail="collection_not_found")
    if requires_reader_scope(collection_id):
        raise HTTPException(status_code=409, detail="managed_document_graph_ingest_unavailable")
    if collection_routed(collection_id):
        raise HTTPException(status_code=409, detail={"error": "collection_fed_by_sharepoint"})
    facts_run_plan(ledger_key(collection_id), None)
    jobs = enqueue_facts_extraction_passes(ledger_key(collection_id))
    if all(job["deduped"] for job in jobs):
        raise HTTPException(
            status_code=409, detail={"error": "facts_extraction_already_running", "job_id": jobs[0]["id"]}
        )
    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="graph.collection.extract",
        resource=f"collection:{collection_id}",
        params={"jobs": len(jobs)},
    )
    return CollectionExtractResult(
        job_id=jobs[0]["id"],
        status=jobs[0]["status"],
        jobs=[CollectionExtractJob(job_id=job["id"], status=job["status"]) for job in jobs],
    )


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
    ambiguous: Optional[int] = None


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
    except RecordRouteOff as exc:
        log_safe(user_id=user_id, action="graph.records.reconcile", params=audit, result="error.off")
        raise HTTPException(
            status_code=409,
            detail={
                "code": "record_route_off",
                "hint": "Turn on graph.record_route and graph.source_anchors; document mode keeps this off.",
            },
        ) from exc
    except RecordReconcileBusy as exc:
        log_safe(user_id=user_id, action="graph.records.reconcile", params=audit, result="error.in_progress")
        raise HTTPException(
            status_code=409,
            detail={"code": "record_reconcile_in_progress", "hint": "A sweep is running. Try again when it ends."},
        ) from exc
    log_safe(
        user_id=user_id,
        action="graph.records.reconcile",
        params={**audit, "kinds": result["kinds"], "orphans_deleted": result["orphans_deleted"]},
    )
    return RecordReconcileResult(**result)


class RecordRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["skill", "memory", "organisation"]


class RecordRemoveResult(BaseModel):
    kind: str
    anchors_removed: int
    collection_removed: bool
    orphans_deleted: int
    orphan_sweep_skipped: bool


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
    except RecordSwitchOn as exc:
        log_safe(user_id=user_id, action="graph.records.remove", params=audit, result="error.switch_on")
        raise HTTPException(
            status_code=409,
            detail={
                "code": "record_switch_on",
                "hint": "Turn off graph.record_skills_memory first, or the next sweep writes these back.",
            },
        ) from exc
    except RecordReconcileBusy as exc:
        log_safe(user_id=user_id, action="graph.records.remove", params=audit, result="error.in_progress")
        raise HTTPException(
            status_code=409,
            detail={"code": "record_reconcile_in_progress", "hint": "A sweep is running. Try again when it ends."},
        ) from exc
    log_safe(user_id=user_id, action="graph.records.remove", params=result)
    return RecordRemoveResult(**result)


class AmbiguousOrganisation(BaseModel):
    name: Optional[str] = None
    row_ids: List[str]
    mentioned_by: List[str] = []
    node_id: Optional[str] = None
    names: List[str] = []


class OrganisationNameSeen(BaseModel):
    node_id: str
    names: List[str]


class ProposedOrganisationMerge(BaseModel):
    canonical_id: str
    merged_id: str


class OrganisationReviewResult(BaseModel):
    enabled: bool
    table: Optional[str]
    refusal: Optional[str]
    rows: int
    names_too_short: int
    ambiguous: List[AmbiguousOrganisation]
    names_seen: List[OrganisationNameSeen]
    proposed_merges: List[ProposedOrganisationMerge]
    truncated: bool


@router.get("/organisations/review", response_model=OrganisationReviewResult)
def graph_organisations_review(
    limit: int = Query(200, ge=1, le=1000),
    user: dict = Depends(require_admin),
    _backend: None = Depends(_source_anchors_on_this_backend),
) -> OrganisationReviewResult:
    """What the Entity List could not settle: names that match two or more rows (linked to neither), Organisations
    from other evidence whose name matches no row, and those that match exactly one row, as merge entries for
    `POST /api/admin/graph/merges/apply`. Answers for the caller: it needs the list table, and shows only the names
    and mentioning sources they may read. Nothing is written."""
    from src.organisation_list import CallerCannotReadOrganisationList, OrganisationListUnreadable

    try:
        return OrganisationReviewResult(**organisation_review(user, limit=limit))
    except CallerCannotReadOrganisationList as err:
        raise HTTPException(
            status_code=403,
            detail={"code": "organisation_list_not_readable", "hint": "You need read access to the Entity List table."},
        ) from err
    except OrganisationListUnreadable as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "organisation_list_unreadable", "hint": f"The Entity List can't be read: {exc}."},
        ) from exc


MAX_MERGES_PER_REQUEST = 100


def require_graph_merge_tools() -> None:
    from app.switches import switch_value

    if not switch_value("graph_merge_tools"):
        raise HTTPException(status_code=404, detail="Not Found")


def _extraction_in_flight() -> Optional[Dict[str, str]]:
    from connectors.sharepoint.facts_exclusions import PruneRefused, _refuse_while_extracting
    from src.repositories import source_connections_repo

    connections = source_connections_repo().list(source_type="sharepoint")
    try:
        _refuse_while_extracting([str(connection.get("id")) for connection in connections])
    except PruneRefused as exc:
        return {
            "reason": exc.error,
            "message": "A facts-extraction pass or submitted batch is in flight; try again once it has finished.",
        }
    return None


class MergeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_id: str
    merged_id: str
    allow_disjoint: bool = False
    drop_internal_edges: bool = False
    keep_canonical_attr_values: bool = False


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


class ExtractionInFlight(BaseModel):
    reason: str
    message: str


class MergeCounts(BaseModel):
    aliases_moved: int = 0
    claims_moved: int = 0
    claims_already_on_canonical: Optional[int] = None
    edges_moved: Optional[int] = None
    edges_collapsed: Optional[int] = None
    edge_claims_moved: Optional[int] = None
    edge_claims_already_on_canonical: Optional[int] = None
    proposals_dropped: Optional[int] = None
    internal_edges_dropped: Optional[int] = None
    internal_edge_claims_dropped: Optional[int] = None
    claim_attrs_added: Optional[int] = None
    claim_attr_values_dropped: Optional[int] = None
    disjoint_evidence: Optional[bool] = None
    evidence_unknown: Optional[bool] = None
    edge_claims_left: Optional[int] = None


class MergeResultRow(BaseModel):
    canonical_id: str
    merged_id: str
    status: str
    merge_id: Optional[str] = None
    counts: Optional[MergeCounts] = None
    reason: Optional[str] = None
    message: Optional[str] = None
    edge_types: Optional[List[str]] = None
    attr_keys: Optional[List[str]] = None
    canonical_verdict: Optional[str] = None
    merged_verdict: Optional[str] = None
    edge_id: Optional[str] = None
    survivor_id: Optional[str] = None


class MergeTotals(BaseModel):
    merged: int
    skipped: int
    refused: int


class MergeApplyResult(BaseModel):
    dry_run: bool
    results: List[MergeResultRow]
    totals: MergeTotals
    extraction_in_flight: Optional[ExtractionInFlight] = None
    stopped_by: Optional[ExtractionInFlight] = None
    not_attempted: int = 0


class MergeLogEntry(BaseModel):
    id: str
    kind: str
    canonical_id: str
    merged_id: str
    type: str
    aliases: List[str]
    counts: MergeCounts
    applied_by: str
    applied_at: Optional[str] = None
    undone_at: Optional[str] = None
    undone_by: Optional[str] = None
    restored_node_id: Optional[str] = None


class MergeLogPage(BaseModel):
    data: List[MergeLogEntry]
    has_more: bool
    next_cursor: Optional[str] = None


class MergeUndoResult(BaseModel):
    id: str
    kind: str
    restored_node_id: Optional[str] = None
    aliases_restored: int
    claims_restored: int
    claims_gone: int
    edges_restored: Optional[int] = None
    edges_gone: Optional[int] = None
    edge_claims_restored: Optional[int] = None
    edge_claims_gone: Optional[int] = None
    new_node_removed: Optional[bool] = None


class SeparateResult(BaseModel):
    id: Optional[str] = None
    node_id: str
    new_node_id: Optional[str] = None
    aliases_moved: int
    claims_moved: int
    edge_claims_left: int
    edge_claim_ids_left: List[str]
    dry_run: bool
    extraction_in_flight: Optional[ExtractionInFlight] = None


@router.post("/merges/apply", dependencies=[Depends(require_admin), Depends(refuse_agent_surface_credential), Depends(require_admin_all_surface), Depends(require_graph_merge_tools)])
def graph_merges_apply(body: MergeApplyRequest, user: dict = Depends(require_admin_all_surface)) -> MergeApplyResult:
    """Apply a reviewed list of Node merges, each in its own transaction.

    Safe to stop and re-run: a merge already applied is skipped. A merge is
    refused when the Nodes differ in type, their evidence sits in disjoint
    collections without `allow_disjoint`, they carry different corrections, or
    a relationship links them without `drop_internal_edges`, or the same quote
    gives them different values for an attribute without
    `keep_canonical_attr_values`, or the Node to merge away is a row of the
    Entity List. `dry_run` runs the
    same checks and returns the same per-merge counts, then writes nothing.
    A real run answers `409` while a facts-extraction pass or submitted batch
    is in flight, and checks again before each merge: extraction starting
    mid-run stops it at the next merge, with `stopped_by` and `not_attempted`
    saying what is left. A dry run reports it as `extraction_in_flight`.
    """
    in_flight = _extraction_in_flight()
    if in_flight and not body.dry_run:
        raise HTTPException(status_code=409, detail=in_flight)
    user_id, _email = identity_for_audit(user)
    result = graph_merge_repo().apply_merges(
        [entry.model_dump() for entry in body.merges],
        applied_by=user_id,
        dry_run=body.dry_run,
        stop_check=_extraction_in_flight,
    )
    log_safe(
        user_id=user_id,
        action="graph.merge.apply",
        params={
            "dry_run": body.dry_run,
            **result["totals"],
            "not_attempted": result["not_attempted"],
            "stopped_by": result["stopped_by"]["reason"] if result["stopped_by"] else None,
        },
    )
    return MergeApplyResult(**result, extraction_in_flight=in_flight)


@router.get("/merges", dependencies=[Depends(require_admin), Depends(refuse_agent_surface_credential), Depends(require_admin_all_surface), Depends(require_graph_merge_tools)])
def graph_merges_list(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[int] = Query(default=None, ge=1),
    _user: dict = Depends(require_admin_all_surface),
) -> MergeLogPage:
    """List past merges and separations, newest first, with what each moved.

    Names every alias a merge moved, whatever collection it came from."""
    return MergeLogPage(**graph_merge_repo().list_entries(limit=limit, before_seq=cursor))


@router.post("/merges/{merge_id}/undo", dependencies=[Depends(require_admin), Depends(refuse_agent_surface_credential), Depends(require_admin_all_surface), Depends(require_graph_merge_tools)])
def graph_merges_undo(merge_id: str, user: dict = Depends(require_admin_all_surface)) -> MergeUndoResult:
    """Undo one merge or separation.

    A merged Node comes back under a new id, because Node ids are never reused.
    Undo the newest change to a Node first; an older one answers `409` and
    names it. Evidence whose document has since been removed, replaced or
    re-extracted cannot come back and is counted as gone, and new claims from a
    re-extraction stay on the canonical Node. Undo is reliable only before the
    next re-extraction of those documents.
    """
    in_flight = _extraction_in_flight()
    if in_flight:
        raise HTTPException(status_code=409, detail=in_flight)
    user_id, _email = identity_for_audit(user)
    try:
        return MergeUndoResult(**graph_merge_repo().undo(merge_id, undone_by=user_id))
    except MergeLogEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Merge not found") from exc
    except MergeRefused as exc:
        raise HTTPException(status_code=409, detail={"reason": exc.reason, "message": exc.message, **exc.detail}) from exc
    except SubjectNotFound as exc:
        raise HTTPException(
            status_code=409,
            detail={"reason": "node_not_found", "message": f"Node {exc} no longer exists, so this cannot be undone."},
        ) from exc


@router.post("/nodes/{node_id}/separate", dependencies=[Depends(require_admin), Depends(refuse_agent_surface_credential), Depends(require_admin_all_surface), Depends(require_graph_merge_tools)])
def graph_node_separate(node_id: str, body: SeparateRequest, user: dict = Depends(require_admin_all_surface)) -> SeparateResult:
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
    return SeparateResult(**result, extraction_in_flight=in_flight)
