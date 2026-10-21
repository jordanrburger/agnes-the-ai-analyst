from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.instance_config import get_session_analysis_clustering_config, get_session_analysis_findings_config
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.repositories import session_topic_findings_repo
from src.repositories.session_topic_findings_pg import FindingNotDismissable

router = APIRouter(prefix="/api/admin/session-analysis/taxonomy", tags=["admin-session-analysis"])

FindingKind = Literal["low_success", "recurring_missing_knowledge", "repeated_teaching"]
FindingStatus = Literal["open", "acted", "dismissed", "resolved"]
FindingLevel = Literal["topic", "category"]


class TopicFindingRouting(BaseModel):
    route: Literal["skill", "memory", "held"] = Field(
        description="skill: the failures are procedural and a skill proposal was drafted (see proposal_id). "
        "memory: they are about what is true, so the finding stays with memory. held: judged procedural, but the "
        "draft was refused (see problem)."
    )
    reason: str
    decided_by: Literal["rule", "model"] = Field(
        description="rule: the sampled failure types alone ruled a procedure out, with no LLM call."
    )
    decided_at: datetime
    model: str | None = None
    problem: Literal["incomplete_draft", "copies_conversation", "unusable_output"] | None = None


class TopicFinding(BaseModel):
    id: str
    node_id: str
    node_name: str | None
    level: str
    parent_id: str | None
    node_status: str
    kind: FindingKind
    status: FindingStatus
    window_start: datetime = Field(description="The start of the window in which the finding was detected.")
    window_end: datetime = Field(description="The end of the latest window in which the finding's condition held.")
    metrics: dict[str, float | int | None] = Field(
        description="The numbers the condition was judged on when the finding was detected: counts, rates and the "
        "instance's rate. Later runs never change them."
    )
    evidence: list[str] = Field(
        description="A sample of the conversations behind the finding when it was detected, as `source/thread_id` "
        "keys, newest first."
    )
    proposal_id: str | None = Field(
        description="The skill proposal drafted from a low-success Topic Finding, once there is one."
    )
    routing: TopicFindingRouting | None = Field(
        None,
        description="For a low-success Topic Finding: whether the drafter sent it to a skill or left it with memory, "
        "and why. Absent until the drafter has read it, and always for a Category.",
    )
    detected_at: datetime
    updated_at: datetime
    dismissed_by: str | None


class TopicFindingAvailability(BaseModel):
    available: bool
    reason: str | None


class TopicFindings(BaseModel):
    availability: TopicFindingAvailability
    counts: dict[str, dict[str, int]] = Field(description="Findings by status, then by kind.")
    findings: list[TopicFinding]


def require_findings_on() -> None:
    if not switch_value("session_analysis_topic_findings"):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "session_analysis_topic_findings_disabled",
                "message": "Topic Findings need the session_analysis_topic_findings switch on",
            },
        )


def availability() -> dict[str, Any]:
    if get_session_analysis_findings_config() is None:
        return {"available": False, "reason": "Topic Findings need session analysis on"}
    if get_session_analysis_clustering_config() is None:
        return {"available": False, "reason": "Topic Findings need Conversation Topics, and clustering is off"}
    return {"available": True, "reason": None}


def _finding(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "evidence": list(row.get("evidence") or []), "metrics": dict(row.get("metrics") or {})}


@router.get("/findings", response_model=TopicFindings)
def list_findings(
    status: Annotated[list[FindingStatus] | None, Query(description="Only findings in these statuses.")] = None,
    kind: Annotated[list[FindingKind] | None, Query(description="Only findings of these kinds.")] = None,
    level: FindingLevel | None = Query(default=None, description="Only findings on Topics, or on Categories."),
    node_id: str | None = Query(default=None, max_length=64, description="Only findings on this node."),
    limit: int = Query(default=200, ge=1, le=1000),
    _user: dict = Depends(require_admin),
) -> dict:
    """Topic Findings, newest first: Conversation Topics and Categories with low success, recurring missing knowledge or repeated teaching.

    A daily job evaluates every active Topic and Category over a trailing
    window and records at most one open finding per node and kind. A finding
    resolves itself once its condition has stayed clear for a full window; it
    never changes anything by itself. `evidence` names sample conversations
    by key, so this read is audited. Answers `404` while the
    `session_analysis_topic_findings` switch is off.
    """
    repo = session_topic_findings_repo()
    require_findings_on()
    rows = repo.findings(
        statuses=tuple(status) if status else None,
        kinds=tuple(kind) if kind else None,
        level=level,
        node_id=node_id,
        limit=limit,
    )
    return {"availability": availability(), "counts": repo.counts(), "findings": [_finding(r) for r in rows]}


@router.post("/findings/{finding_id}/dismiss", response_model=TopicFinding)
def dismiss_finding(finding_id: str, user: dict = Depends(require_admin)) -> dict:
    """Dismiss an open or acted-on finding.

    It stops flagging its node. The same node and kind are flagged again only
    after the condition has stayed clear for a full window and then returns.
    """
    repo = session_topic_findings_repo()
    require_findings_on()
    try:
        row = repo.dismiss(finding_id, user_id=user["id"], now=datetime.now(UTC))
    except FindingNotDismissable as exc:
        raise HTTPException(
            status_code=409, detail={"code": "conflict", "message": f"a {exc.status} finding cannot be dismissed"}
        ) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"no finding {finding_id}"})
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.finding.dismiss",
        resource=f"session_topic_finding:{finding_id}",
        params={"finding_id": finding_id, "node_id": row["node_id"], "kind": row["kind"]},
        result="success",
    )
    return _finding(row)
