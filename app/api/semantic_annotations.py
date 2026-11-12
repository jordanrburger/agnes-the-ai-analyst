from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.semantic_models import _can_read_model, _export_denied_message
from app.auth.access import require_admin
from app.auth.dependencies import _get_db, get_current_user
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.semantic.annotation_review import AnnotationReviewError, submit_finding
from src.semantic.effective import active_annotations_by_model, annotations_enabled, effective_row

router = APIRouter(tags=["semantic"])

AnnotationStatus = Literal["active", "suspended", "orphaned", "retired", "superseded", "landed"]


class SemanticFindingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(..., min_length=3, max_length=1000)
    action: Literal["create", "update", "retire"] = "create"
    op: Literal["append_caveat", "replace_text"] | None = None
    new_text: str | None = Field(None, max_length=4000)
    statement: str = Field(..., min_length=1, max_length=2000)
    annotation_id: str | None = Field(None, max_length=100)
    supersedes_memory_item_ids: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=50)


class SemanticFindingOut(BaseModel):
    proposal_id: str
    status: str
    action: str
    address: str
    directive_findings: list[dict[str, Any]]


class SemanticAnnotationOut(BaseModel):
    address: str
    op: str
    text: str
    proposal_id: str | None


class SemanticAnnotationAdminOut(BaseModel):
    id: str
    model_id: str
    address: str
    op: str
    text: str
    base_text: str
    status: str
    status_reason: str | None
    proposal_id: str | None
    supersedes_id: str | None
    created_by: str | None
    created_at: datetime
    status_changed_at: datetime


class SemanticAnnotationListOut(BaseModel):
    annotations: list[SemanticAnnotationOut]


class SemanticAnnotationAdminListOut(BaseModel):
    annotations: list[SemanticAnnotationAdminOut]


def _admin_repo():
    from src.repositories import semantic_annotations_repo

    repo = semantic_annotations_repo()
    if not annotations_enabled():
        raise HTTPException(status_code=409, detail={"error": "feature_disabled"})
    return repo


def _error(exc: AnnotationReviewError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail})


@router.post("/api/admin/semantic-findings", status_code=201, response_model=SemanticFindingOut)
@refreshes_admin_queue
def submit_semantic_finding(body: SemanticFindingIn, user: dict = Depends(require_admin)) -> SemanticFindingOut:
    """Submit a finding about one attribute of a source-owned semantic model.

    It opens a proposal in the memory review queue (`target_kind=semantic_model`); approving it there writes a
    semantic annotation that every reader of the model receives.
    """
    _admin_repo()
    try:
        proposal = submit_finding(
            actor_id=str(user["id"]),
            address=body.address,
            action=body.action,
            op=body.op,
            new_text=body.new_text,
            statement=body.statement,
            annotation_id=body.annotation_id,
            supersedes_memory_item_ids=body.supersedes_memory_item_ids,
        )
    except AnnotationReviewError as exc:
        raise _error(exc) from exc
    payload = proposal.get("payload") or {}
    log_safe(
        user_id=str(user["id"]),
        action="semantic_finding.submit",
        resource=f"improvement_proposal:{proposal['id']}",
        params={"address": payload.get("address"), "action": body.action, "op": payload.get("op")},
        result="success",
    )
    return SemanticFindingOut(
        proposal_id=proposal["id"],
        status=proposal["status"],
        action=proposal["action"],
        address=str(payload.get("address") or ""),
        directive_findings=list(proposal.get("directive_findings") or []),
    )


@router.get("/api/admin/semantic-annotations", response_model=SemanticAnnotationAdminListOut)
def list_semantic_annotations(
    model_id: str | None = Query(None, max_length=500),
    status: AnnotationStatus | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: dict = Depends(require_admin),
) -> SemanticAnnotationAdminListOut:
    """Semantic annotations, newest first, with the source text each was drafted against."""
    rows = _admin_repo().list(model_id=model_id, status=status, limit=limit)
    return SemanticAnnotationAdminListOut(annotations=[SemanticAnnotationAdminOut.model_validate(r) for r in rows])


@router.get("/api/admin/semantic-annotations/{annotation_id}", response_model=SemanticAnnotationAdminOut)
def get_semantic_annotation(annotation_id: str, user: dict = Depends(require_admin)) -> SemanticAnnotationAdminOut:
    """One semantic annotation, with the source text it was drafted against."""
    row = _admin_repo().get(annotation_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "annotation_not_found"})
    return SemanticAnnotationAdminOut.model_validate(row)


def require_semantic_model_reader(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    from src.repositories import semantic_model_repo

    row = semantic_model_repo().get_by_slug(slug)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Semantic model '{slug}' not found")
    if not _can_read_model(user, row, conn):
        raise HTTPException(status_code=403, detail=_export_denied_message(slug))
    return row


@router.get("/api/semantic-models/{slug}/annotations", response_model=SemanticAnnotationListOut)
def list_model_annotations(
    slug: str,
    row: dict = Depends(require_semantic_model_reader),
) -> SemanticAnnotationListOut:
    """The approved caveats and corrections every reader of this semantic model currently receives.

    Readable by the same callers as the model's YAML export. Empty while semantic annotations are switched off.
    """
    if not annotations_enabled():
        return SemanticAnnotationListOut(annotations=[])
    applied = set(effective_row(row)["annotation_ids"])
    rows = active_annotations_by_model([row["id"]]).get(row["id"], [])
    return SemanticAnnotationListOut(
        annotations=[SemanticAnnotationOut.model_validate(r) for r in rows if r["id"] in applied]
    )
