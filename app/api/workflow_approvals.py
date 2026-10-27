from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_enabled
from app.artifacts.access import require_person
from app.auth.dependencies import get_current_user, require_session_token
from src.workflows import approvals
from src.workflows.errors import ApprovalClosed, NotEligible, PayloadConflict, WorkflowError

router = APIRouter(tags=["workflows"], dependencies=[Depends(require_workflows_enabled)])


class ApprovalItem(BaseModel):
    id: str
    artifact_id: str | None = None
    run_id: str | None = None
    step: str | None = None
    contract: str | None = None
    stage: int
    policy: str
    owner_routed: bool
    payload_hash: str
    evidence_digest: str
    policy_digest: str
    expires_at: datetime
    created_at: datetime
    reason_required: bool = Field(
        default=False,
        description="True when rejecting needs a reason, because the action sits inside a rework block that repeats with it.",
    )
    content: dict[str, Any] | None = Field(
        default=None,
        description="The exact destination, payload and evidence digests; null when the content cannot be verified.",
    )


class ApprovalList(BaseModel):
    data: list[ApprovalItem]


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject"]
    payload_hash: str = Field(
        min_length=1, max_length=100, description="The payload_hash of the content you reviewed; a mismatch is refused."
    )
    reason: str | None = Field(
        default=None,
        max_length=2000,
        description="Why you reject it. Required when the item says reason_required; a rework block repeats with it.",
    )


class DecisionOut(BaseModel):
    id: str
    state: str
    decided_via: str | None = None
    decided_at: datetime | None = None


def _refused(exc: WorkflowError) -> HTTPException:
    status = 403 if isinstance(exc, NotEligible) else 409 if isinstance(exc, ApprovalClosed | PayloadConflict) else 400
    return HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message})


@router.get("/api/workflow-approvals", response_model=ApprovalList)
def list_my_approvals(
    limit: int = Query(100, ge=1, le=200),
    artifact_id: str | None = Query(default=None, max_length=100, description="Only this workflow's approvals."),
    user: Any = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Workflow approvals waiting for you: the actions you are the named approver of, or may answer as the owner or an active deputy."""
    return {"data": approvals.list_pending(require_person(user), limit, artifact_id)}


@router.post("/api/workflow-approvals/{approval_id}/decision", response_model=DecisionOut)
def decide_approval(approval_id: str, body: DecisionBody, user: Any = Depends(require_session_token)) -> dict[str, Any]:
    """Approve or reject one workflow action. Only a person in an interactive session may; tokens and agents are refused."""
    person = require_person(user)
    try:
        decided = approvals.decide_by_person(
            approval_id=approval_id,
            user_id=person,
            approve=body.decision == "approve",
            payload_hash=body.payload_hash,
            reason=body.reason,
        )
    except WorkflowError as exc:
        raise _refused(exc) from exc
    return {
        "id": decided["id"],
        "state": decided["state"],
        "decided_via": decided["decided_via"],
        "decided_at": decided["decided_at"],
    }
