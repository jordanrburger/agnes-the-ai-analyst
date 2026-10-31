"""Cross-domain semantic coverage, and muting its checks — REST surface.

``GET /api/admin/semantic-model/coverage`` answers "what does each connected
data source still lack", across every domain (semantic model, metrics,
glossary, skill, agent, knowledge base) and across every source type. The
POST/DELETE ``…/coverage/tags`` pair maintains the one input the report has
no other way to learn: which skill / agent / knowledge domain is ABOUT which
source.

The ``/api/admin/semantic-layer/mutes`` trio (F4.3) is the other side of the
same page: an admin who has read a finding, decided it is expected, and wants
it to stop shouting can silence it — but never anonymously. A mute stores who
muted it, when, and (asked for everywhere, required nowhere) why, and every
read hands those back, so a check that stopped appearing can always be told
apart from a check that was fixed. F4.2's health roll-up consumes these; this
file only creates, lists and deletes them.

Deliberately a different path from ``GET /api/admin/semantic-layer/coverage``
(``app/api/keboola_semantic_layer_refresh.py``), which is the Keboola-only
binding-coverage report. That endpoint is unchanged and un-deprecated — it is
one of the providers this one aggregates, not a duplicate to retire.

**Postgres-only** (A3 PG-first ratchet). Every route here resolves its
repository (``resource_source_tags_repo()`` / ``semantic_health_mutes_repo()``)
through a dependency, so on a DuckDB-backed instance
``RequiresPostgresBackend`` is raised *before* the request body is even
validated and ``app/main.py`` translates it to a typed
``501 requires_postgres_backend``. No hand-rolled try/except, and no route
that answers 422 on an instance whose real answer is "this needs Postgres".
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from src.models.semantic_health_mutes import MUTE_SCOPE_FORMS, parse_mute_scope
from src.semantic.coverage import LOCAL_BUCKET_ID, TAG_DOMAIN_BY_RESOURCE_TYPE

logger = logging.getLogger(__name__)
router = APIRouter()

#: The resource types a source can be tagged with — the three domains the
#: coverage report scores off ``resource_source_tags``. Anything else would
#: write a row no column ever reads.
TAGGABLE_RESOURCE_TYPES = tuple(TAG_DOMAIN_BY_RESOURCE_TYPE)


def _tags_repo() -> Any:
    """Resolve the Postgres-only tags repository AS A DEPENDENCY.

    Not inside the handler body: FastAPI solves dependencies before it
    validates the request body, so raising here is what makes a DuckDB-backed
    instance answer the typed ``501`` rather than a ``422`` about a field it
    could never have used anyway.
    """
    from src.repositories import resource_source_tags_repo

    return resource_source_tags_repo()


def _mutes_repo() -> Any:
    """Resolve the Postgres-only mutes repository AS A DEPENDENCY — same
    reasoning as :func:`_tags_repo`."""
    from src.repositories import semantic_health_mutes_repo

    return semantic_health_mutes_repo()


class CoverageAction(BaseModel):
    label: str
    href: str


class CoverageDomainCell(BaseModel):
    status: str
    detail: str
    action: CoverageAction | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class CoverageSourceRow(BaseModel):
    source_id: str
    source_type: str
    name: str
    domains: dict[str, CoverageDomainCell]


class CrossDomainCoverageResponse(BaseModel):
    sources: list[CoverageSourceRow]


class SemanticHealthSyncRow(BaseModel):
    source_id: str
    name: str
    last_sync_status: str | None = None
    last_sync_at: Any = None
    last_sync_error: str | None = None
    owned_model_count: int | None = None
    scan_scope: Any = None


class SemanticHealthOrphanedModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    model_id: str
    slug: str | None = None
    source: str | None = None
    source_ref: str | None = None


class SemanticHealthTableBinding(BaseModel):
    model_config = ConfigDict(extra="allow")

    binding: str
    metric_id: str | None = None
    name: str | None = None
    missing_tables: list[str] = Field(default_factory=list)
    table_id: str | None = None
    column_count: int | None = None


class SemanticHealthInvalidModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    model_id: str
    slug: str | None = None
    validation_errors: Any = None


class SemanticHealthMetricRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    metric_id: str
    name: str | None = None


class SemanticHealthDuplicateMetric(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    sources: list[str | None] = Field(default_factory=list)
    expressions: list[str] = Field(default_factory=list)


class SemanticHealthFailingMetric(BaseModel):
    model_config = ConfigDict(extra="allow")

    metric_id: str
    name: str | None = None
    error: str


class SemanticHealthMissingRelationship(BaseModel):
    model_config = ConfigDict(extra="allow")

    model_id: str
    metric_name: str | None = None
    datasets: list[str] = Field(default_factory=list)


class SemanticHealthCoverageSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    missing_count: int = 0
    partial_count: int = 0


class SemanticHealthMute(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    scope: str
    reason: str | None = None
    muted_by: str
    muted_at: datetime | None = None
    expires_at: datetime | None = None


class SemanticHealthResponse(BaseModel):
    sources: list[SemanticHealthSyncRow]
    orphaned_models: list[SemanticHealthOrphanedModel]
    orphaned_table_bindings: list[SemanticHealthTableBinding]
    invalid_models: list[SemanticHealthInvalidModel]
    metrics_missing_description: list[SemanticHealthMetricRef]
    duplicate_metric_names: list[SemanticHealthDuplicateMetric]
    metrics_fail_to_execute: list[SemanticHealthFailingMetric]
    metrics_missing_relationships: list[SemanticHealthMissingRelationship]
    coverage_summary: SemanticHealthCoverageSummary
    mutes: list[SemanticHealthMute]


class SemanticMutesResponse(BaseModel):
    items: list[SemanticHealthMute]
    count: int


class CoverageTag(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    resource_type: str
    resource_id: str
    source_id: str
    tagged_by: str | None = None
    tagged_at: datetime | None = None


class SemanticLayerOption(BaseModel):
    key: str
    label: str


class SemanticLayerTagResource(BaseModel):
    resource_id: str
    label: str


class SemanticLayerTagType(BaseModel):
    key: str
    label: str
    id_format: str
    resources: list[SemanticLayerTagResource]


class SemanticLayerSource(BaseModel):
    id: str
    name: str
    source_type: str


class SemanticLayerMuteSource(BaseModel):
    id: str
    label: str


class SemanticLayerSyncSummary(BaseModel):
    last_status: str | None = None
    last_completed_at: str | None = None
    last_result: Any = None
    fallback_last_sync_at: str | None = None
    fallback_synced_count: int = 0
    fallback_source_count: int = 0
    fallback_unavailable: bool = False


class SemanticLayerPageContext(BaseModel):
    domains: list[SemanticLayerOption]
    feedback_statuses: list[str]
    tag_types: list[SemanticLayerTagType]
    sources: list[SemanticLayerSource]
    mute_sources: list[SemanticLayerMuteSource]
    sync: SemanticLayerSyncSummary


COVERAGE_DOMAIN_LABELS = {
    "semantic": "Semantic",
    "metrics": "Metrics",
    "glossary": "Glossary",
    "skill": "Skill",
    "agent": "Agent",
    "knowledge_base": "Knowledge base",
}


def semantic_layer_page_context() -> dict[str, Any]:
    from app.api.semantic_sources_refresh import get_sync_status_summary
    from app.resource_types import RESOURCE_TYPES, ResourceType
    from src.models.semantic_feedback import FEEDBACK_STATUSES
    from src.repositories import source_connections_repo
    from src.semantic.coverage import DOMAINS, LOCAL_BUCKET_NAME, TAG_RESOURCE_TYPE_BY_DOMAIN

    tag_types = []
    for domain in ("skill", "agent", "knowledge_base"):
        resource_type = TAG_RESOURCE_TYPE_BY_DOMAIN[domain]
        spec = RESOURCE_TYPES[ResourceType(resource_type)]
        resources = [
            {
                "resource_id": item.get("resource_id"),
                "label": f"{block.get('name')} · {item.get('name')}" if block.get("name") else item.get("name"),
            }
            for block in spec.list_blocks()
            for item in block.get("items") or []
        ]
        tag_types.append(
            {"key": resource_type, "label": spec.display_name, "id_format": spec.id_format, "resources": resources}
        )
    sources = [
        {"id": c["id"], "name": c.get("name") or c["id"], "source_type": c.get("source_type") or ""}
        for c in source_connections_repo().list()
    ]
    mute_sources = [{"id": LOCAL_BUCKET_ID, "label": LOCAL_BUCKET_NAME}] + [
        {"id": source["id"], "label": source["name"] + (f" ({source['source_type']})" if source["source_type"] else "")}
        for source in sources
    ]
    return {
        "domains": [{"key": key, "label": COVERAGE_DOMAIN_LABELS[key]} for key in DOMAINS],
        "feedback_statuses": list(FEEDBACK_STATUSES),
        "tag_types": tag_types,
        "sources": sources,
        "mute_sources": mute_sources,
        "sync": get_sync_status_summary(),
    }


@router.get("/api/admin/semantic-layer/page-context", response_model=SemanticLayerPageContext)
async def get_semantic_layer_page_context(user: dict = Depends(require_admin)):
    """The vocabulary /admin/semantic-layer renders around its four reports: the
    coverage domains, the feedback statuses, what can be tagged to a source,
    the sources a check can be muted for, and the semantic sync status."""
    return await asyncio.to_thread(semantic_layer_page_context)


class CoverageTagCreate(BaseModel):
    resource_type: str
    resource_id: str
    source_id: str


@router.get("/api/admin/semantic-model/coverage", response_model=CrossDomainCoverageResponse)
async def get_cross_domain_coverage(
    source: str | None = None,
    user: dict = Depends(require_admin),
    tags_repo: Any = Depends(_tags_repo),
):
    """Coverage of every connected data source, per domain (admin only).

    Each source carries one entry per domain with ``status``
    (``ok`` | ``partial`` | ``missing`` | ``not_applicable``), a
    one-sentence ``detail``, an optional ``action`` naming the create flow
    that fills it, and a ``raw`` payload as deep as that source type's
    connector can compute (rich for Keboola, thin elsewhere — see
    ``src/semantic/coverage.py``).

    ``?source=<id>`` narrows to one source; ``__local__`` is the synthetic
    bucket for registered tables belonging to no connection.

    Recomputed live, never cached: the Keboola provider makes upstream calls,
    so the work runs off the event loop — one slow project must not stall
    every other request in the process.
    """
    from src.semantic.coverage import compute_cross_domain_coverage

    return await asyncio.to_thread(compute_cross_domain_coverage, source)


@router.get("/api/admin/semantic-layer/health", response_model=SemanticHealthResponse)
async def get_semantic_layer_health(
    user: dict = Depends(require_admin),
    mutes_repo: Any = Depends(_mutes_repo),
):
    """Is the semantic layer trustworthy right now (admin only)?

    Sync failures, models whose source was deleted or renamed away from under
    them, documents that failed validation, three cheap static quality checks
    (a metric with no description, one name defined twice with a different
    formula, a cross-dataset metric with no declared relationship between the
    datasets it touches), a roll-up of F4.1's coverage counts, and every
    active mute (F4.3) — one report for the admin banner, the CLI, and MCP.

    ``mutes_repo`` is resolved as a dependency for the same reason the
    coverage/tags routes are: on a DuckDB-backed instance this must answer
    the typed ``501`` before any work runs, not a partial report missing the
    one field (which findings are silenced) F4.3 exists to keep visible.
    """
    from src.semantic.coverage import compute_semantic_layer_health

    return await asyncio.to_thread(compute_semantic_layer_health)


@router.post("/api/admin/semantic-model/coverage/tags", status_code=201, response_model=CoverageTag)
def create_coverage_tag(
    body: CoverageTagCreate,
    user: dict = Depends(require_admin),
    tags_repo: Any = Depends(_tags_repo),
):
    """Record that a skill / agent / knowledge domain is about a data source.

    409 when the same triple is already tagged — "already recorded" is
    information the admin asked for, not something to swallow into a second
    identical row that would make the roll-up count one skill twice.
    """
    from sqlalchemy.exc import IntegrityError

    from src.repositories import source_connections_repo

    resource_type = (body.resource_type or "").strip()
    resource_id = (body.resource_id or "").strip()
    source_id = (body.source_id or "").strip()

    if resource_type not in TAGGABLE_RESOURCE_TYPES:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown_resource_type",
                "message": (f"{resource_type!r} is not taggable; expected one of {', '.join(TAGGABLE_RESOURCE_TYPES)}"),
            },
        )
    if not resource_id:
        raise HTTPException(
            status_code=400, detail={"error": "missing_resource_id", "message": "resource_id is required"}
        )
    if source_connections_repo().get(source_id) is None:
        # A tag pointing at a source that does not exist can never appear in
        # the report, so accepting it would be a silent no-op forever.
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown_source", "message": f"no source connection {source_id!r}"},
        )

    try:
        return tags_repo.create(
            resource_type=resource_type,
            resource_id=resource_id,
            source_id=source_id,
            tagged_by=user.get("email") or user.get("id"),
        )
    except IntegrityError:
        existing = [
            t for t in tags_repo.list_for_resource(resource_type, resource_id) if t.get("source_id") == source_id
        ]
        raise HTTPException(
            status_code=409,
            detail={
                "error": "already_tagged",
                "message": f"{resource_type} {resource_id!r} is already tagged to {source_id!r}",
                "tag_id": existing[0]["id"] if existing else None,
            },
        ) from None


@router.delete("/api/admin/semantic-model/coverage/tags/{tag_id}", status_code=204)
async def delete_coverage_tag(
    tag_id: str,
    user: dict = Depends(require_admin),
    tags_repo: Any = Depends(_tags_repo),
):
    """Remove one source tag. 404 when it does not exist, so an admin never
    reads a success for a deletion that removed nothing."""
    if not tags_repo.delete(tag_id):
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown_tag", "message": f"no coverage tag {tag_id!r}"},
        )


# ---------------------------------------------------------------------------
# Muting a check (F4.3) — turning one off is allowed; doing it anonymously is
# not. Every route below is `require_admin`: muting is what makes a finding
# stop shouting, so the authority to do it is the authority that reads the
# report. (Widening this to a source's owner waits on F2's `SEMANTIC_SOURCE`
# resource type, which does not exist yet.)
# ---------------------------------------------------------------------------


class MuteCreate(BaseModel):
    """One mute. ``muted_by`` is deliberately NOT a field — it is taken from the
    authenticated caller, because a signature you can address to somebody else
    is not a signature.

    The caps matter for the same reason they do on feedback: the columns are
    ``TEXT``/``VARCHAR`` and generous enough that no genuine mute hits them.
    """

    scope: str = Field(max_length=200)
    reason: str | None = Field(default=None, max_length=2000)
    # Parsed by pydantic from ISO-8601. `None` = permanent until unmuted.
    expires_at: datetime | None = None


def _parsed_scope(raw: str) -> tuple[str, str | None]:
    """Normalize + validate a scope, returning ``(scope, source_id)``, or raise
    the typed 400.

    A malformed scope is refused rather than stored: the row would otherwise
    sit in the muted list looking like a silenced check while the check it
    meant to silence carries on firing — the one outcome worse than either
    "muted" or "not muted".

    The domain half must name a coverage domain: the roll-up matches the stored
    scope string against those names, so any other domain would silence nothing.
    Only the source half comes back, for the caller to check against the
    connections table.
    """
    from src.semantic.coverage import DOMAINS

    scope = (raw or "").strip()
    try:
        source_id, domain = parse_mute_scope(scope)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_scope",
                "message": str(exc),
                "expected": list(MUTE_SCOPE_FORMS),
            },
        ) from None
    if domain is not None and domain not in DOMAINS:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown_domain",
                "message": f"{domain!r} is not a coverage domain — expected one of {', '.join(DOMAINS)}",
                "expected": list(DOMAINS),
            },
        )
    return scope, source_id


def _future_expiry(value: datetime | None) -> datetime | None:
    """Reject an expiry that has already passed; treat a naive one as UTC.

    A mute expired at the moment it is written silences nothing but is
    indistinguishable, in the list, from one that works. A naive timestamp is
    read as UTC rather than as the server's local zone so the same request body
    means the same instant regardless of where the process runs.
    """
    if value is None:
        return None
    expires_at = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "expires_in_past",
                "message": f"{expires_at.isoformat()} has already passed — a mute expiring in the past silences nothing",
            },
        )
    return expires_at


@router.post("/api/admin/semantic-layer/mutes", status_code=201, response_model=SemanticHealthMute)
def create_mute(
    body: MuteCreate,
    user: dict = Depends(require_admin),
    mutes_repo: Any = Depends(_mutes_repo),
):
    """Silence one check, on the record (admin only).

    Returns the stored row — ``muted_by``, ``muted_at``, ``reason`` and all —
    so the caller sees the signature it just left rather than a bare ``201``.

    409 when an ACTIVE mute already covers the scope: two rows for one check
    read as two independent judgements when it is one, and unmuting either
    would leave the check silent with no visible reason why. 404 when the scope
    names a source connection that does not exist — a mute pointing at nothing
    silences nothing, forever, while looking like it works.
    """
    from src.audit_helpers import log_safe
    from src.repositories import source_connections_repo

    scope, source_id = _parsed_scope(body.scope)

    if source_id is not None and source_id != LOCAL_BUCKET_ID:
        # `__local__` is exempt: it is a real row in the coverage report
        # (registered tables belonging to no connection) but not a
        # `source_connections` id, and refusing it would leave the row admins
        # most often want to mute unmutable.
        if source_connections_repo().get(source_id) is None:
            raise HTTPException(
                status_code=404,
                detail={"error": "unknown_source", "message": f"no source connection {source_id!r}"},
            )

    expires_at = _future_expiry(body.expires_at)

    existing = mutes_repo.find_active_for_scope(scope)
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "already_muted",
                "message": (
                    f"{scope!r} is already muted by {existing.get('muted_by') or 'someone'} — "
                    "unmute it first to replace the reason"
                ),
                "mute_id": existing["id"],
            },
        )

    reason = (body.reason or "").strip() or None
    row = mutes_repo.create(
        scope=scope,
        reason=reason,
        muted_by=user.get("email") or user.get("id"),
        expires_at=expires_at,
    )

    log_safe(
        user_id=user.get("id"),
        action="semantic_health_mute.create",
        resource=row["id"],
        params={"scope": scope, "reason": reason, "expires_at": expires_at.isoformat() if expires_at else None},
    )
    return row


@router.get("/api/admin/semantic-layer/mutes", response_model=SemanticMutesResponse)
async def list_mutes(
    include_expired: bool = False,
    user: dict = Depends(require_admin),
    mutes_repo: Any = Depends(_mutes_repo),
):
    """Every check currently silenced, and by whom (admin only).

    Its own route rather than a corner of the health report: this is the answer
    to "what are we not being told about", and an admin auditing that should
    not have to fetch (and re-compute) the whole health roll-up to read it.
    F4.2's health response includes the same rows — the list is deliberately
    reachable from both.

    ``?include_expired=true`` adds the lapsed ones. The silence ends at the
    expiry; the record of who chose it does not.
    """
    items = mutes_repo.list_all() if include_expired else mutes_repo.list_active()
    return {"items": items, "count": len(items)}


@router.delete("/api/admin/semantic-layer/mutes/{mute_id}", status_code=204)
async def delete_mute(
    mute_id: str,
    user: dict = Depends(require_admin),
    mutes_repo: Any = Depends(_mutes_repo),
):
    """Unmute — the check starts reporting again (admin only).

    404 when the mute does not exist, so an admin never reads a success for an
    unmute that unmuted nothing and then wonders why the warning is still
    quiet.
    """
    from src.audit_helpers import log_safe

    if not mutes_repo.delete(mute_id):
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown_mute", "message": f"no semantic-layer mute {mute_id!r}"},
        )

    log_safe(
        user_id=user.get("id"),
        action="semantic_health_mute.delete",
        resource=mute_id,
        params={},
    )
