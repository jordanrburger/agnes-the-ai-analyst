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
    message: str


class BackfillResponse(BaseModel):
    added: list[BackfilledArtifact]
    skipped_no_description: list[SkippedArtifact]
    skipped_no_description_total: int
    skipped_decided: list[SkippedArtifact]
    failed: list[FailedArtifact]
    remaining: int


@router.post("/backfill", response_model=BackfillResponse)
def backfill_brain_artifacts(body: BackfillRequest, user: dict = Depends(require_admin)) -> BackfillResponse:
    """Add up to `limit` Final artifacts that have a summary and no Brain decision to the Brain, oldest first; with `dry_run` nothing is written. An artifact whose Brain decision changed after it was selected is listed under `skipped_decided`. Artifacts without a summary are listed as skipped (the first 50, with the full count), artifacts that could not be added are listed as failed, and `remaining` counts those with a summary still waiting."""
    from app.api.artifacts import _service
    from app.artifacts import access as pub_access
    from app.auth.super_admin import super_admin_refusal
    from src.artifacts import brain
    from src.corporate_memory.curator_routing import domain_profiles
    from src.corporate_memory.sharing import DomainSharing

    if not brain.available():
        raise HTTPException(
            status_code=409,
            detail={"error": "brain_unavailable", "message": "adding an artifact to the Brain is not available"},
        )
    if not pub_access.admin_sees_every_artifact(user):
        if pub_access.admin_level_withheld(user):
            raise super_admin_refusal(
                "With super admin mode on, only a super admin sees every artifact on this instance."
            )
        message = (
            pub_access.narrowed_admin_message(user)
            if pub_access.admin_level_narrowed(user)
            else "adding artifacts to the Brain in bulk is for admins"
        )
        raise HTTPException(status_code=403, detail={"error": "admin_required", "message": message})
    svc = _service()
    candidates, without_summary, remaining, without_total = svc.repo.brain_backfill_candidates(body.limit)
    profiles = domain_profiles()
    sharing = DomainSharing.load()
    added: list[BackfilledArtifact] = []
    failed: list[FailedArtifact] = []
    decided: list[SkippedArtifact] = []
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
            failed.append(FailedArtifact(id=row["id"], title=row["title"], error=exc.code, message=exc.message))
            continue
        if result.result == "skipped":
            decided.append(SkippedArtifact(id=row["id"], title=row["title"]))
            continue
        added.append(BackfilledArtifact(id=row["id"], title=row["title"], domain_label=result.domain_label))
    return BackfillResponse(
        added=added,
        skipped_no_description=[SkippedArtifact(id=r["id"], title=r["title"]) for r in without_summary],
        skipped_no_description_total=without_total,
        skipped_decided=decided,
        failed=failed,
        remaining=remaining,
    )
