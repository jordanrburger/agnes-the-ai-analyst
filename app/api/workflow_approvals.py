from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_authoring
from app.api.workflows_authority import visible_title
from app.artifacts.access import require_person
from app.auth.dependencies import get_current_user, require_session_token
from src.workflows import approvals
from src.workflows.errors import ApprovalClosed, IdempotencyConflict, NotEligible, PayloadConflict, WorkflowError

router = APIRouter(tags=["workflows"], dependencies=[Depends(require_workflows_authoring)])


class OriginSourceOut(BaseModel):
    kind: str = Field(
        description="fixed, binding, step, run_input, run, loop, rework, unknown or added (a value Agnes set itself)."
    )
    binding: str | None = None
    binding_kind: str | None = None
    step: str | None = None
    path: list[str] | None = None
    producer: str | None = Field(
        default=None, description="For a step source: agent, action, person, workflow or other."
    )
    alias: str | None = None
    loop: str | None = Field(default=None, description="For a loop source: item or iteration.")
    root: str | None = None
    by: str | None = Field(
        default=None, description="For an added source: email_sender_binding, connection_binding or agnes."
    )


class FieldOriginOut(BaseModel):
    field: str
    sources: list[OriginSourceOut]
    declared: bool | None = Field(
        default=None, description="False for a field the action added itself; absent in the run console."
    )
    sent: bool | None = Field(
        default=None, description="On an approval, false for a declared field that was left empty and so is not sent."
    )
    truncated: bool = False


class ApproverUnavailableOut(BaseModel):
    agent_name: str | None = Field(default=None, description="The approving agent's name.")
    reason: str | None = Field(default=None, description="What went wrong, for support.")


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
    origins: list[FieldOriginOut] | None = Field(
        default=None,
        description=(
            "Where the workflow takes each field of the action from, read on the server from the definition pinned "
            "to the approval's own run. Null whenever the content is not shown or the definition does not agree with it."
        ),
    )
    destination_titles: dict[str, str] | None = Field(
        default=None,
        description=(
            "The title of each destination in content.destination that is an artifact the reader can open, keyed "
            "like content.destination. A destination the reader cannot open has no entry; null when none has one."
        ),
    )
    markdown_fields: list[str] = Field(
        default_factory=list,
        description=(
            "The fields of content.payload.input that the action's contract declares as Markdown (artifact.update's "
            "markdown), so a client may show a rendered preview of them beside the exact text."
        ),
    )
    approver_unavailable: ApproverUnavailableOut | None = Field(
        default=None,
        description=(
            "Set while an agent stage waits because the approving agent could not answer (an error, not a refusal). "
            "Nothing is sent; the owner or an active deputy answers with retry or hand_to_person."
        ),
    )


class ApprovalDetail(ApprovalItem):
    state: str = Field(
        description="pending, approved, consumed, denied, expired, cancelled or escalated (handed to a person); a "
        "pending approval past its deadline reads expired."
    )
    workflow_title: str | None = Field(
        default=None, description="The workflow's title, shown even to a reader without access to the workflow."
    )
    step_title: str | None = Field(default=None, description="The step's title in the workflow, when it has one.")
    decision_reason: str | None = Field(
        default=None, description="Why the approval was refused, when it was refused with a reason."
    )
    workflow_url: str | None = Field(
        default=None, description="Where the reader may open the workflow; null when they have no access to it."
    )


class ApprovalList(BaseModel):
    data: list[ApprovalItem]


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject", "retry", "hand_to_person"] = Field(
        description="approve or reject a person approval. For an agent stage whose approving agent could not answer: "
        "retry asks the agent again, hand_to_person lets a person decide instead (the next stage when it is a "
        "person's, else the person named for escalation or the owner)."
    )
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


def _with_destination_titles(items: list[dict[str, Any]], user: Any) -> list[dict[str, Any]]:
    from src.repositories import artifacts_repo
    from src.workflows.contracts import REGISTRY

    repo = artifacts_repo()
    seen: dict[str, str | None] = {}

    def title_of(artifact_id: str) -> str | None:
        if artifact_id not in seen:
            seen[artifact_id] = visible_title(user, repo.get(artifact_id))
        return seen[artifact_id]

    out: list[dict[str, Any]] = []
    for item in items:
        contract = REGISTRY.get(item.get("contract") or "")
        destination = (item.get("content") or {}).get("destination")
        titles: dict[str, str] = {}
        if contract is not None and isinstance(destination, dict):
            for field in contract.destinations:
                value = destination.get(field.path)
                title = title_of(value) if "artifact" in field.binding_kinds and isinstance(value, str) else None
                if title:
                    titles[field.path] = title
        out.append({**item, "destination_titles": titles or None})
    return out


def _refused(exc: WorkflowError) -> HTTPException:
    status = (
        403
        if isinstance(exc, NotEligible)
        else 409
        if isinstance(exc, ApprovalClosed | PayloadConflict | IdempotencyConflict)
        else 400
    )
    return HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message})


@router.get("/api/workflow-approvals", response_model=ApprovalList)
def list_my_approvals(
    limit: int = Query(100, ge=1, le=200),
    artifact_id: str | None = Query(default=None, max_length=100, description="Only this workflow's approvals."),
    user: Any = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Workflow approvals waiting for you: the actions you are the named approver of, or may answer as the owner or an active deputy."""
    return {"data": _with_destination_titles(approvals.list_pending(require_person(user), limit, artifact_id), user)}


def _workflow_url(artifact_id: str | None, run_id: str | None, user: Any) -> str | None:
    if not artifact_id:
        return None
    from urllib.parse import quote

    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo, workflow_authority_repo, workflows_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or workflows_repo().get(artifact_id) is None:
        return None
    page = f"/workflows/{quote(artifact_id, safe='')}"
    run_link = f"{page}?tab=runs&run={quote(run_id, safe='')}" if run_id else f"{page}?tab=runs"
    level = effective_level(user, artifact)
    if level is not None and at_least(level, "manage"):
        return run_link
    if artifact.get("status") != "trashed" and workflow_authority_repo().is_active_deputy(
        artifact_id, require_person(user), datetime.now(UTC)
    ):
        return run_link
    if level is not None and at_least(level, "read"):
        return page
    return None


@router.get("/api/workflow-approvals/{approval_id}", response_model=ApprovalDetail)
def show_approval(approval_id: str, user: Any = Depends(get_current_user)) -> dict[str, Any]:
    """One workflow approval, for the person it was asked of, or for the owner or an active deputy of an owner-routed one. It needs no access to the workflow itself."""
    try:
        detail = approvals.view_approval(approval_id, require_person(user))
    except NotEligible as exc:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such approval"}) from exc
    [titled] = _with_destination_titles([detail], user)
    return {**titled, "workflow_url": _run_url(detail.get("artifact_id"), detail.get("run_id"), user)}


def _run_url(artifact_id: str | None, run_id: str | None, user: Any) -> str | None:
    from src.repositories import workflow_runs_repo
    from src.workflows.engine.runs import RunRefused, authorize_run

    run = workflow_runs_repo().get(run_id) if run_id else None
    if run is None or run["id"] == run["root_run_id"]:
        return _workflow_url(artifact_id, run_id, user)
    try:
        root = authorize_run(user, run, require_person(user), whole_tree=True, deputy_may_view=True)
    except RunRefused:
        return _workflow_url(artifact_id, None, user)
    return _workflow_url(root["artifact_id"], root["id"], user)


@router.post("/api/workflow-approvals/{approval_id}/decision", response_model=DecisionOut)
def decide_approval(
    approval_id: str,
    body: DecisionBody,
    user: Any = Depends(require_session_token),
    idempotency_key: str | None = Header(
        default=None,
        max_length=200,
        description="A key you choose per decision. Resending the same decision with it returns the first result; "
        "the same key with a different decision is refused with 409.",
    ),
) -> dict[str, Any]:
    """Approve or reject one workflow action, or answer an agent stage whose approving agent could not answer. Only a person in an interactive session may; tokens and agents are refused."""
    person = require_person(user)
    try:
        if body.decision in approvals.UNAVAILABLE_ACTIONS:
            decided = approvals.answer_unavailable(
                approval_id=approval_id, user_id=person, action=body.decision, payload_hash=body.payload_hash
            )
        else:
            decided = approvals.decide_by_person(
                approval_id=approval_id,
                user_id=person,
                approve=body.decision == "approve",
                payload_hash=body.payload_hash,
                reason=body.reason,
                idempotency_key=idempotency_key or None,
            )
    except WorkflowError as exc:
        raise _refused(exc) from exc
    return {
        "id": decided["id"],
        "state": decided["state"],
        "decided_via": decided["decided_via"],
        "decided_at": decided["decided_at"],
    }
