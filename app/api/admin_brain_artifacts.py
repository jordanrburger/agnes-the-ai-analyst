from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from src.artifacts.errors import ArtifactError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/brain-artifacts", tags=["admin"])


class BackfillRequest(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    dry_run: bool = False


class BackfilledArtifact(BaseModel):
    id: str
    title: str | None = None
    domain_label: str | None = None


class SkippedArtifact(BaseModel):
    id: str
    title: str | None = None


class FailedArtifact(BaseModel):
    id: str
    title: str | None = None
    error: str


class BackfillResponse(BaseModel):
    added: list[BackfilledArtifact]
    skipped_no_description: list[SkippedArtifact]
    skipped_no_description_total: int
    failed: list[FailedArtifact]
    remaining: int


@router.post("/backfill", response_model=BackfillResponse)
def backfill_brain_artifacts(body: BackfillRequest, user: dict = Depends(require_admin)) -> BackfillResponse:
    """Add up to `limit` Final artifacts that have a summary and no Brain decision to the Brain, oldest first; with `dry_run` nothing is written. Artifacts without a summary are listed as skipped (the first 50, with the full count), artifacts that could not be added are listed as failed, and `remaining` counts those with a summary still waiting."""
    from app.api.artifacts import _service
    from src.artifacts import brain
    from src.corporate_memory.curator_routing import domain_profiles
    from src.corporate_memory.sharing import DomainSharing

    if not brain.available():
        raise HTTPException(
            status_code=409,
            detail={"error": "brain_unavailable", "message": "adding an artifact to the Brain is not available"},
        )
    svc = _service()
    candidates, without_summary, remaining, without_total = svc.repo.brain_backfill_candidates(body.limit)
    profiles = domain_profiles()
    sharing = DomainSharing.load()
    added: list[BackfilledArtifact] = []
    failed: list[FailedArtifact] = []
    for row in candidates:
        if body.dry_run:
            label = brain.domain_label(brain.route(str(row["title"] or ""), row["head_summary"], profiles))
            added.append(BackfilledArtifact(id=row["id"], title=row["title"], domain_label=label))
            continue
        try:
            result = svc.set_brain(
                actor={"id": str(user.get("id") or "")},
                artifact_id=row["id"],
                added=True,
                backfill=True,
                profiles=profiles,
                sharing=sharing,
            )
        except ArtifactError as exc:
            logger.warning("brain artifacts backfill: failed %s", row["id"], exc_info=True)
            failed.append(FailedArtifact(id=row["id"], title=row["title"], error=str(exc) or type(exc).__name__))
            continue
        added.append(BackfilledArtifact(id=row["id"], title=row["title"], domain_label=result.domain_label))
    return BackfillResponse(
        added=added,
        skipped_no_description=[SkippedArtifact(id=r["id"], title=r["title"]) for r in without_summary],
        skipped_no_description_total=without_total,
        failed=failed,
        remaining=remaining,
    )
