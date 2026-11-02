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

FindingKind = Literal["low_success", "recurring_missing_knowledge", "repeated_teaching", "agent_low_success"]
FindingStatus = Literal["open", "acted", "dismissed", "resolved"]
FindingLevel = Literal["topic", "category", "agent"]


class AgentFindingRules(BaseModel):
    across_topics: bool = Field(description="The agent's behavioural failures span at least two Conversation Topics.")
    not_explained: bool = Field(
        description="No open knowledge or skill proposal, and none decided within the window, rests on the same "
        "conversations or their Topics."
    )
    many_people: bool = Field(
        description="The failures come from at least three people, and no one person holds more than a third of them."
    )
    editable: bool = Field(
        description="The agent's instructions are inline, an Instruction Artifact or a git file, and not a "
        "Personal agent's built-in rules."
    )


class AgentFindingQualification(BaseModel):
    qualifies: bool = Field(description="Every rule holds, so the finding may go to the instruction drafter.")
    rules: AgentFindingRules
    waiting_on: list[str] = Field(description="The proposals the finding waits for before it can qualify.")
    instructions: Literal["inline", "artifact", "git"] | None = Field(
        description="Where the agent's instructions live; `git` is applied by the repository's maintainers."
    )
    not_editable_reason: str | None = Field(
        description="Why the instructions cannot be edited: `default_agent`, `personal_agent_built_in`, "
        "`agent_missing` or `unknown_source`."
    )
    checked_at: datetime = Field(description="When the daily job last checked the rules.")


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
    node_id: str | None = Field(description="The Conversation Topic or Category; null on an agent finding.")
    agent_id: str | None = Field(description="The agent an agent finding is about; null on a Topic Finding.")
    agent_name: str | None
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
        "and why. Absent until the drafter has read it, always for a Category, and while the "
        "`session_analysis_skill_proposals` switch is off, when a skill proposal's `proposal_id` is left out too.",
    )
    detected_at: datetime
    updated_at: datetime
    dismissed_by: str | None
    qualification: AgentFindingQualification | None = Field(
        description="On an agent finding, whether it qualifies for an Instruction Proposal, rechecked by each daily "
        "run while it is open. Null on a Topic Finding."
    )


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


def agent_findings_on() -> bool:
    return bool(switch_value("agent_instruction_proposals"))


def skill_proposals_on() -> bool:
    return bool(switch_value("session_analysis_skill_proposals"))


def _finding(row: dict[str, Any], *, skills: bool) -> dict[str, Any]:
    out = {**row, "evidence": list(row.get("evidence") or []), "metrics": dict(row.get("metrics") or {})}
    if not skills and row.get("routing"):
        skill_drafted = (row["routing"] or {}).get("route") == "skill"
        out = {**out, "routing": None, "proposal_id": None if skill_drafted else row.get("proposal_id")}
    return out


@router.get("/findings", response_model=TopicFindings)
def list_findings(
    status: Annotated[list[FindingStatus] | None, Query(description="Only findings in these statuses.")] = None,
    kind: Annotated[list[FindingKind] | None, Query(description="Only findings of these kinds.")] = None,
    level: FindingLevel | None = Query(default=None, description="Only findings on Topics, or on Categories."),
    node_id: str | None = Query(default=None, max_length=64, description="Only findings on this node."),
    agent_id: str | None = Query(default=None, max_length=64, description="Only findings about this agent."),
    limit: int = Query(default=200, ge=1, le=1000),
    _user: dict = Depends(require_admin),
) -> dict:
    """Topic Findings, newest first: Conversation Topics and Categories with low success, recurring missing knowledge or repeated teaching, and agents with low success.

    A daily job evaluates every active Topic and Category over a trailing
    window and records at most one open finding per node and kind. While the
    `agent_instruction_proposals` switch is on it also evaluates every named
    agent against the rest of the instance on the same Topics, records at
    most one open agent finding per agent, and keeps its `qualification` for
    an Instruction Proposal current; while that switch is off agent findings
    are left out. A finding resolves itself once its condition has stayed
    clear for a full window; it never changes anything by itself. `evidence`
    names sample conversations by key, so this read is audited. Answers
    `404` while the `session_analysis_topic_findings` switch is off.
    """
    repo = session_topic_findings_repo()
    require_findings_on()
    agents = agent_findings_on()
    skills = skill_proposals_on()
    rows = repo.findings(
        statuses=tuple(status) if status else None,
        kinds=tuple(kind) if kind else None,
        level=level,
        node_id=node_id,
        agent_id=agent_id,
        include_agents=agents,
        limit=limit,
    )
    return {
        "availability": availability(),
        "counts": repo.counts(include_agents=agents),
        "findings": [_finding(r, skills=skills) for r in rows],
    }


@router.post("/findings/{finding_id}/dismiss", response_model=TopicFinding)
def dismiss_finding(finding_id: str, user: dict = Depends(require_admin)) -> dict:
    """Dismiss an open or acted-on finding.

    It stops flagging its node or agent. The same node or agent and kind are
    flagged again only after the condition has stayed clear for a full window
    and then returns. An agent finding answers `404` while the
    `agent_instruction_proposals` switch is off.
    """
    repo = session_topic_findings_repo()
    require_findings_on()
    current = repo.get(finding_id)
    if current is None or (current.get("agent_id") and not agent_findings_on()):
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"no finding {finding_id}"})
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
        params={"finding_id": finding_id, "node_id": row["node_id"], "agent_id": row["agent_id"], "kind": row["kind"]},
        result="success",
    )
    return _finding(row, skills=skill_proposals_on())
