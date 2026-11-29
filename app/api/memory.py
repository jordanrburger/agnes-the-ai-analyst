"""Corporate memory endpoints — domain catalog, delivery bundle, detection-run ledger."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from app.auth.access import can_access, can_access_session, require_admin
from app.auth.super_admin import require_super_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from app.cursor import MAX_OFFSET
from src.audit_helpers import identity_for_audit, log_safe
from src.repositories import memory_domains_repo
from src.sharepoint_access import turn_marks

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memory", tags=["memory"])


class MemoryDomainOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    icon: str | None = None
    color: str | None = None


class MemoryDomainListResponse(BaseModel):
    domains: list[MemoryDomainOut]


@router.get("/domains", response_model=MemoryDomainListResponse)
async def list_memory_domains(
    user: dict = Depends(get_current_user),
):
    """List all memory domains for pickers and dropdowns.

    Returns every row in ``memory_domains``. Authenticated users only — the
    domain catalog is non-sensitive metadata.
    """
    domains = memory_domains_repo().list()
    return {
        "domains": [
            {
                "id": d["id"],
                "slug": d["slug"],
                "name": d["name"],
                "description": d["description"],
                "icon": d["icon"],
                "color": d["color"],
            }
            for d in domains
        ]
    }


@router.get("/admin/detection-runs")
async def admin_detection_runs(
    page: Annotated[int, Query(le=MAX_OFFSET)] = 1,
    per_page: int = 20,
    user: dict = Depends(require_admin),
):
    """Recent corporate-memory detection runs (issue #1971 Part 3), newest
    first.

    PG-only: ``memory_detection_runs_repo()`` raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance, translated to a
    typed ``501`` by the app-wide handler in ``app/main.py``.
    """
    from src.repositories import memory_detection_runs_repo

    page = max(page, 1)
    per_page = max(1, min(per_page, 100))
    offset = (page - 1) * per_page
    repo = memory_detection_runs_repo()
    runs = repo.list_recent(limit=per_page, offset=offset)
    return {
        "runs": runs,
        "total": repo.count(),
        "page": page,
        "per_page": per_page,
    }


def _build_per_domain_markdown(slug: str, user: dict, conn: duckdb.DuckDBPyConnection) -> Response:
    from src.corporate_memory.delivery import audience_for, delivery_enabled, domain_bundle, render_domain_bundle

    dom = memory_domains_repo().get_by_slug(slug)
    if not dom:
        raise HTTPException(status_code=404, detail="memory_domain_not_found")
    if isinstance(user, PRINCIPAL_TYPES):
        allowed = can_access_session(user, "memory_domain", dom["id"])
    else:
        allowed = can_access(user["id"], "memory_domain", dom["id"], conn)
    if not allowed:
        raise HTTPException(status_code=403, detail="no_grant")

    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action="memory.bundle_download",
        resource=f"memory_domain:{dom['id']}",
        params={"slug": slug},
    )
    if delivery_enabled():
        body, items = domain_bundle(audience_for(user), dom)
        turn_marks.note_memory_items(items)
    else:
        body = render_domain_bundle(dom, [])
    return Response(content=body, media_type="text/markdown; charset=utf-8")


def build_agent_bundle(user, conn=None, *, now=None, delivery=None, ranked_only: bool = False) -> dict:
    """The token-budgeted bundle of memory items this caller receives.

    The whole of ``GET /api/memory/bundle``'s selection, lifted out of the
    route so a server-side caller (the chat sandbox's ``km_*.md``, the engine
    workspace tarball) computes the same answer without an HTTP round trip.
    Empty while ``corporate_memory_v2`` is off or on the DuckDB backend.
    """
    from app.instance_config import get_memory_rules_budget
    from src.corporate_memory.delivery import agent_bundle, delivery_enabled

    budget = None if ranked_only else get_memory_rules_budget().total
    if delivery_enabled():
        return agent_bundle(user, budget_tokens=budget, now=now, delivery=delivery)
    return {"mandatory": [], "approved": [], "token_estimate": 0, "token_budget": budget}


@router.get("/bundle")
async def get_bundle(
    request: Request,
    domain: str | None = None,
    include: Literal["personal"] | None = Query(
        None,
        description=(
            "`personal` adds the caller's own notes under `personal` (`{notes, text}`), within the personal share "
            "of the memory budget, for `agnes pull` to write to their workspace. Only for the person's own "
            "sign-in or personal access token, never a chat session's token; `null` when it does not apply."
        ),
    ),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Token-budgeted bundle of memory items for AI agent injection.

    Every active memory item in the caller's audience and granted domains, the
    ranked core set within the token budget (``approved``; ``mandatory`` is
    always empty and kept for older clients). Empty while
    ``corporate_memory_v2`` is off.

    With ``?domain=<slug>`` the response is ``text/markdown``: the
    deterministic per-domain bundle ``agnes pull`` writes to
    ``~/.claude/memory/<slug>/bundle.md``, whose md5 the sync manifest
    carries. RBAC: the caller must have a ``MEMORY_DOMAIN`` grant on the
    domain (admins bypass per ``can_access``).
    """
    if domain:
        return _build_per_domain_markdown(domain, user, conn)

    bundle = await asyncio.to_thread(build_agent_bundle, user, conn)
    turn_marks.note_memory_items([*bundle["mandatory"], *bundle["approved"]])

    params: dict = {"mandatory_count": len(bundle["mandatory"]), "approved_count": len(bundle["approved"])}
    if include == "personal":
        from app.chat.session_memory import own_credential, personal_bundle

        try:
            personal = personal_bundle(user, own=own_credential(request, user))
        except Exception:
            logger.exception("memory bundle: personal notes unavailable; the response leaves them out")
        else:
            bundle = {**bundle, "personal": personal}
            params["personal_count"] = (personal or {}).get("notes", 0)
    user_id, _email = identity_for_audit(user)
    log_safe(user_id=user_id, action="memory.bundle_download", resource="memory:bundle", params=params)
    return bundle


class StageRunOut(BaseModel):
    status: str | None
    created_at: str | None
    finished_at: str | None
    error: str | None = None
    summary: dict[str, int | str]


class StageOut(BaseModel):
    kind: str
    counts: dict[str, int]
    recent: list[StageRunOut]


class CostRowOut(BaseModel):
    purpose: str | None
    calls: int
    cost_usd: float


class SignalVolumeOut(BaseModel):
    by_kind: dict[str, int]
    by_origin: dict[str, int]


class JudgementRowOut(BaseModel):
    signal_kind: str
    approved_as_is: int
    approved_edited: int
    rejected: int
    open: int
    approved_auto: int = Field(
        default=0,
        description="Of approved_as_is, the proposals approved with no reviewer: applied automatically under the "
        "approval policy. A decision is a reviewer's only when its policy decision is `review`.",
    )
    rejected_auto: int = Field(
        default=0,
        description="Of rejected, the proposals closed with no reviewer: already known, or their evidence withdrawn.",
    )


class EmbeddingsOut(BaseModel):
    available: bool
    fallback: str | None


class KaiOut(BaseModel):
    active: int
    withdrawn: int


class CaptureHealthOut(BaseModel):
    refs: int = Field(description="Knowledge-signal references found in conversations; the sum of every bucket below.")
    stored: int = Field(description="References stored as memory signals.")
    questions: int = Field(description="Missing-knowledge references stored as Open Knowledge Questions.")
    dropped: dict[str, int] = Field(description="References the signal pass dropped, by reason.")
    pending: int = Field(description="References on captures waiting for a retry.")
    abandoned: int = Field(description="References on captures abandoned after repeated failures.")
    untracked: int = Field(description="References on captures stored before per-reference outcomes were recorded.")
    pending_conversations: int = Field(description="Conversations whose capture is waiting for a retry.")
    abandoned_conversations: int = Field(description="Conversations whose capture was abandoned.")


class UnbackedProposalOut(BaseModel):
    id: str
    subject: str
    status: str


class UnbackedEvidenceOut(BaseModel):
    count: int = Field(
        description="Open memory proposals with live signal evidence that no stored signal of its conversation backs, "
        "leaving out evidence kept because its quote is still in the conversation."
    )
    proposals: list[UnbackedProposalOut] = Field(description="The oldest of those proposals, at most 100.")
    kept_by_quote: int = Field(
        default=0,
        description="Memory proposals, open or decided, with live evidence a conversation re-read kept because its "
        "quote is still in the conversation; no stored signal backs it, so it is counted here and not above.",
    )


class RereadEvidenceOut(BaseModel):
    kept: int = Field(
        description="Proposal evidence a conversation re-read did not find again but kept, because its quote is "
        "still in the conversation."
    )
    withdrawn: int = Field(description="Proposal evidence a conversation re-read withdrew.")


class ReviewBucketOut(BaseModel):
    count: int
    oldest_at: datetime | None = Field(
        default=None, description="Since when the longest-waiting proposal in this group has waited."
    )


class ReviewWorkOut(BaseModel):
    open: int = Field(
        description="Every proposal still open for review, of any age: the number Review shows as Waiting."
    )
    open_by_kind: dict[str, int] = Field(
        description="The same open proposals by target kind: memory, semantic_model and, when skill proposals are on, "
        "skill."
    )
    waiting_on_person: ReviewBucketOut = Field(
        description="Open proposals only a person can move: checks finished or not run for this kind, or sent to a "
        "person (budget too small, checks never ran, statement to revise, an item's check stopped passing). Age is "
        "since the proposal was made."
    )
    stuck_on_budget: ReviewBucketOut = Field(
        description="Memory proposals whose checks stopped because the daily check budget ran out. Age is since that "
        "run stopped."
    )
    stuck_unchecked: ReviewBucketOut = Field(
        description="Memory proposals with no checks and none queued. Age is since the proposal last changed."
    )
    stuck_on_neighbour_recheck: ReviewBucketOut | None = Field(
        default=None,
        description="Memory proposals that would be applied automatically but wait for a neighbouring item's "
        "re-check first, at most 3 days; one that needs a person anyway stays in waiting_on_person. Age is since "
        "their checks finished.",
    )


class QuestionOffersOut(BaseModel):
    asked: int = Field(description="Open knowledge questions offered in chat in the window.")
    answered: int = Field(description="Of those, answered by the person they were offered to.")
    not_me: int = Field(description="Of those, the person said the question is not for them.")
    unanswered: int = Field(description="Of those, neither answered nor declined.")


class FastPathWhatIfOut(BaseModel):
    catch_target: float = Field(description="A catch target the classifier has a cutoff for.")
    conversations_analysed_early: float | None = Field(
        None, description="Share of scored conversations that cutoff would have sent to an early analysis."
    )
    catch_rate: float | None = Field(
        None, description="Share of scored conversations with a correction or taught fact it would have caught."
    )


class FastPathHealthOut(BaseModel):
    enabled: bool = Field(description="Whether `brain_fast_path` is on now.")
    head_version: str | None = Field(None, description="Version of the classifier weights in use.")
    turns_scored: int = Field(0, description="Messages of a person scored in the window.")
    turns_flagged: int = Field(0, description="Scored messages above the cutoff.")
    turns_skipped: dict[str, int] = Field(
        default_factory=dict, description="Messages not scored, by reason: no_head, model_mismatch, no_embeddings."
    )
    conversations_scored: int = Field(0, description="Conversations with at least one scored message.")
    conversations_flagged: int = Field(0, description="Conversations with at least one flagged message.")
    conversations_with_learning: int = Field(
        0, description="Scored conversations where session analysis found a correction or a taught fact."
    )
    caught: int = Field(0, description="Of those, conversations the fast path flagged.")
    catch_rate: float | None = Field(None, description="caught / conversations_with_learning.")
    catch_by_source: dict[str, dict[str, Any]] = Field(
        default_factory=dict, description="The catch numbers per corpus: chat or analyst (Claude Code, Codex)."
    )
    catch_by_language: dict[str, dict[str, Any]] = Field(
        default_factory=dict, description="The catch numbers per detected language of the person's messages."
    )
    early_analyses: int = Field(0, description="Early analyses the fast path ran.")
    early_analyses_with_learning: int = Field(0, description="Early analyses that found a correction or taught fact.")
    precision: float | None = Field(None, description="early_analyses_with_learning / early_analyses.")
    comparison: dict[str, int] = Field(
        default_factory=dict,
        description="Corrections and taught facts found by the early analysis and by the later full analysis of the "
        "same conversation: both, fast_only, normal_only; no_later_analysis when no later analysis ran.",
    )
    median_minutes_to_analysis: float | None = Field(None, description="From the score to the early analysis.")
    median_minutes_to_proposal: float | None = Field(None, description="From the score to the proposal.")
    proposal_statuses: dict[str, int] = Field(
        default_factory=dict, description="Proposals the fast path created, by current status."
    )
    cost_usd: float = Field(0.0, description="Model cost of the fast path's jobs in the window.")
    latency_ms_p50: int | None = Field(None, description="Median time to score the new messages of one conversation.")
    latency_ms_p95: int | None = Field(None, description="95th percentile of that time.")
    what_if: list[FastPathWhatIfOut] = Field(
        default_factory=list, description="What each catch target would have done over the window."
    )


class DecisionOffersOut(BaseModel):
    shown: int = Field(description="Decision cards shown in the window, in web chat, Claude Code and from links.")
    settled: int = Field(description="Of those, settled by someone with the right to decide.")
    answered: int = Field(0, description="Of those, answered without that right and passed to the people who decide.")
    disagreed: int = Field(description="Of those, answered differently from an earlier decision; sent for review.")
    not_sure: int = Field(description="Of those, the person did not know.")
    asked: int = Field(description="Of those, forwarded to a colleague.")
    not_me: int = Field(description="Of those, the person said it is not for them.")
    stopped: int = Field(description="Of those, the person turned cards off.")
    closed: int = Field(0, description="Of those, closed without an answer.")
    open: int = Field(description="Of those, still waiting.")
    median_hours_to_settled: float | None = Field(
        None, description="Median hours from the first card on an item to the answer that settled it."
    )


class QuestionAsksHealthOut(BaseModel):
    asked: int = Field(0, description="Inbox asks made in the last 7 days.")
    answered: int = Field(0, description="Inbox asks answered in the last 7 days, whenever they were made.")
    not_me: int = Field(0, description="Inbox asks passed on with Not me in the last 7 days.")
    dismissed: int = Field(0, description="Inbox asks dismissed in the last 7 days.")
    expired: int = Field(
        0,
        description="Inbox asks closed in the last 7 days without an answer from the person asked: left for 7 days, "
        "or settled by someone else first.",
    )
    escalated: int = Field(
        0,
        description="Inbox asks a curator passed to the domain's Decision Owners as a Decision Request in the last "
        "7 days, while `memory_business_owner_routing` is on.",
    )


class PipelineOut(BaseModel):
    days: int
    fast_path: FastPathHealthOut | None = Field(
        default=None,
        description="The Brain fast path over the window. Null while `brain_fast_path` is off and nothing was scored.",
    )
    question_asks: QuestionAsksHealthOut | None = Field(
        default=None,
        description="Asks to the person most likely to know an open question, over the last 7 days whatever `days` "
        "is. Null while `memory_question_routing` is off.",
    )
    authors_outside_listed_groups: int = Field(
        default=0,
        description="Open proposals from authors in none of the groups that keep their own knowledge: they can reach "
        "everyone, so an admin may want to add the author to a group.",
    )
    stages: list[StageOut]
    cost: list[CostRowOut]
    check_budget_usd: float
    check_spent_today_usd: float
    check_budget_state: Literal["off", "ok", "near", "spent", "over", "too_small"] = Field(
        description="off: the budget is 0; near: 80% of it is spent; spent: no further memory check can start "
        "today; over: today's spend passed the budget; too_small: one check costs more than the whole budget."
    )
    check_budget_too_small: bool = Field(
        description="One check costs more than the whole daily budget, so no reset lets checks run until it is raised."
    )
    check_estimate_usd: float = Field(
        description="What one memory check attempt is expected to cost: the dearest recent attempt with its grading."
    )
    check_budget_resets_at: datetime = Field(
        description="When the daily memory check budget starts again (UTC midnight)."
    )
    checks_waiting: int = Field(
        description="Memory proposals waiting for their checks, including those stopped by a spent budget."
    )
    signals: SignalVolumeOut
    proposals_open: int = Field(
        description="Distinct memory proposals created in the window that are still open, each counted once."
    )
    judgement: list[JudgementRowOut]
    review_work: ReviewWorkOut | None = Field(
        default=None,
        description="What is open for review and what waits on whom.",
    )
    embeddings: EmbeddingsOut
    kai: KaiOut
    captures: CaptureHealthOut
    unbacked_evidence: UnbackedEvidenceOut
    reread_evidence: RereadEvidenceOut | None = Field(
        default=None,
        description="Proposal evidence kept and withdrawn by conversation re-reads in the window.",
    )
    question_offers: QuestionOffersOut | None = Field(
        default=None,
        description="Open knowledge questions offered in chat in the window and what became of them; null while "
        "the memory_question_offers switch is off.",
    )
    decision_offers: DecisionOffersOut | None = Field(
        default=None,
        description="Decision cards shown in the window and what became of them; null while the "
        "memory_decision_offers switch is off.",
    )
    honest_numbers: bool = Field(
        default=False,
        description="Automatic approvals are shown apart from a reviewer's.",
    )


class ImpactComparisonOut(BaseModel):
    basis: Literal["same_topics", "all_conversations"]
    unattributed_conversations: int
    unattributed_success_rate: float | None


class CorpusImpactOut(BaseModel):
    corpus: Literal["chat", "analyst"]
    attributable: bool = Field(
        description="Whether usage is recorded for this corpus in the window. Analyst usage is recorded only from clients that report it, so an analyst corpus with no attributed conversation is not attributable yet: its conversations are left out of the comparison rather than counted as unattributed."
    )
    conversations: int
    conversations_attributed: int
    attributed_success_rate: float | None


class NodeFindingOut(BaseModel):
    id: str
    node_id: str = Field(description="The node the finding is on: this node, or its parent Category.")
    kind: str
    metrics: dict[str, float | int | None]


class NodeItemOut(BaseModel):
    id: str
    title: str


class NodeImpactOut(BaseModel):
    node_id: str
    name: str | None
    parent_id: str | None
    attributed: int
    attributed_succeeded: int
    attributed_success_rate: float | None
    unattributed: int = Field(
        description="Conversations under this node that no item reached, in Conversation Topics where an item reached some conversation."
    )
    unattributed_succeeded: int
    unattributed_success_rate: float | None
    comparable: bool = Field(
        default=True,
        description="Both sides have at least 10 conversations, so the two rates can be set side by side. Set while "
        "`honest_numbers` is true.",
    )
    worse_with_items: bool = Field(
        default=False,
        description="Comparable, and conversations an item reached succeeded at least 15 points less often than "
        "those no item reached. On a Category or Theme the gap must also hold inside its Topics, weighted by the "
        "conversations an item reached. Not a measure of effect. Set when `honest_numbers` is true.",
    )
    findings: list[NodeFindingOut] = Field(
        default_factory=list,
        description="On a node flagged worse_with_items: the open or acted-on Topic Findings on it or on its parent, "
        "while session analysis is on.",
    )
    items: list[NodeItemOut] = Field(
        default_factory=list,
        description="On a node flagged worse_with_items: up to five organisation items that reached its conversations.",
    )
    items_total: int = Field(default=0, description="How many organisation items reached its conversations.")


class ImpactOut(BaseModel):
    days: int
    corpora: list[CorpusImpactOut]
    proposals_created: int
    proposals_open: int
    proposals_decided: int = Field(description="Proposals made in the window that someone has approved or rejected.")
    proposals_applied: int = Field(description="Decided proposals that were approved.")
    proposals_applied_auto: int = Field(
        default=0, description="Of proposals_applied, those approved with no reviewer, under the approval policy."
    )
    proposals_rejected_auto: int = Field(
        default=0,
        description="Of the decided proposals that were rejected, those closed with no reviewer: already known, or "
        "their evidence withdrawn.",
    )
    proposals_checked: int = Field(description="Proposals made in the window whose memory checks have finished.")
    proposals_verified: int = Field(description="Checked proposals whose checks showed a clear lift.")
    share_approved: float | None
    share_verified: float | None
    items_delivered: int
    items_reached: int = Field(
        default=0,
        description="Distinct organisation items with a usage row (delivered, returned by a search or cited) in the "
        "conversations counted in conversations_attributed, so the two agree. A personal or agent note is private "
        "and not counted. Set when `honest_numbers` is true.",
    )
    honest_numbers: bool = Field(
        default=False,
        description="The fields marked so are set and the page shows them.",
    )
    interactive_only: bool = Field(
        default=False,
        description="Conversation counts, rates, the comparison "
        "and every Topic, Category and Theme row count only conversations a person started that ran at least one "
        "turn, leaving out scheduled, delegated, workflow and API runs and notification feeds.",
    )
    conversations_attributed: int
    attributed_success_rate: float | None
    comparison: ImpactComparisonOut
    topics: list[NodeImpactOut] = Field(description="Conversation Topics with an attributed conversation, most first.")
    categories: list[NodeImpactOut] = Field(description="The same comparison rolled up to Conversation Categories.")
    themes: list[NodeImpactOut] = Field(description="The same comparison rolled up to Conversation Themes.")


def _iso_value(value: object) -> object:
    return value.isoformat() if isinstance(value, datetime) else value


class OwnerDigestItemOut(BaseModel):
    kind: Literal["question", "proposal", "decision_request"] = Field(
        description="An open knowledge question you were asked, a memory proposal you may decide, or a Decision "
        "Request for a domain you hold decision rights on."
    )
    item_id: str
    title: str
    people: int = Field(description="How many people asked or support it.")
    since: datetime | None = Field(None, description="When it was first asked or proposed.")
    url: str = Field(description="Where to open it.")
    passed_on: bool = Field(description="A curator asked the Decision Owners to decide it.")
    reason: str | None = Field(None, description="The curator's reason, when passed on.")


class OwnerDigestOut(BaseModel):
    data: list[OwnerDigestItemOut]
    has_more: bool = Field(False, description="Always false: the whole list is returned.")
    next_cursor: str | None = Field(None, description="Always null: the whole list is returned.")


@router.get("/owner-digest", response_model=OwnerDigestOut)
def get_my_owner_digest(user: dict = Depends(require_person_credential)) -> OwnerDigestOut:
    """What waits on you as an owner of a memory domain, passed-on items first, then the most asked and the oldest:
    the open questions you were asked, the memory proposals you may decide and the open Decision Requests for the
    domains you hold decision rights on. The same list as your Owner digest notification, read now. Only your own
    items; `404 not_found` while business-owner routing (`memory_business_owner_routing`) is off."""
    from src.corporate_memory.owner_digest import waiting_for
    from src.corporate_memory.question_routing import owners_on

    if not owners_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    return OwnerDigestOut(
        data=[OwnerDigestItemOut.model_validate(item, from_attributes=True) for item in waiting_for(str(user["id"]))]
    )


@router.get("/pipeline", response_model=PipelineOut)
def memory_pipeline(
    days: int = Query(7, ge=1, le=90),
    _user: dict = Depends(require_admin),
) -> PipelineOut:
    """Corporate memory's loop health for the last `days` days: runs per stage, cost per purpose, signal volume, knowledge-signal references found against signals stored, Open Knowledge Questions, drops by reason, pending, abandoned and pre-tracking references, which add up to the references found, open proposals whose signal evidence no stored signal backs, how reviewers judged each signal kind with the decisions made without a reviewer counted apart, and whether embeddings or the lexical fallback are in use. Admin only."""
    from app.instance_config import get_memory_config
    from src.corporate_memory.loop_health import pipeline

    body = pipeline(days=days, now=datetime.now(UTC), config=get_memory_config() or {})
    body["honest_numbers"] = True
    for stage in body["stages"]:
        for run in stage["recent"]:
            run["created_at"] = _iso_value(run["created_at"])
            run["finished_at"] = _iso_value(run["finished_at"])
    return PipelineOut(**body)


@router.get("/impact", response_model=ImpactOut)
def memory_impact(
    days: int = Query(14, ge=1, le=90),
    _user: dict = Depends(require_admin),
) -> ImpactOut:
    """Corporate memory's impact on chat and analyst conversations in the last `days` days: proposals created and approved, the share verified by memory checks, items delivered, and conversations an item reached with their success rate beside conversations none reached (in the same Conversation Topics when topic clustering has an active run, otherwise all of them), per Topic and rolled up to Category and Theme. That comparison is not a measure of effect: who an item reaches is not random, and reaching a conversation does not mean it was used. A corpus whose usage is not recorded yet is reported as not attributable and left out of the comparison. Both sides count only conversations a person started that ran at least one turn. It also counts the items behind the conversations an item reached, marks which nodes have at least 10 conversations on each side, flags a node whose conversations an item reached succeeded at least 15 points less often (on a Category or Theme, also within its Topics, weighted by the conversations an item reached) with its open Topic Findings and items, and counts the decisions made without a reviewer. Admin only."""
    from app.auth.super_admin import reads_transcript_derived
    from app.switches import switch_value
    from src.corporate_memory.impact import compute_impact

    body = compute_impact(
        days,
        datetime.now(UTC),
        findings_on=bool(switch_value("session_analysis")),
    )
    if not reads_transcript_derived(_user):
        for key in ("topics", "categories", "themes"):
            body[key] = [{**node, "name": None} for node in body[key]]
    return ImpactOut(**body)


class UseReportCorpusOut(BaseModel):
    source: str
    conversations_with_facets: int
    conversations_reached: int = Field(description="Conversations with any usage row for an organisation item.")
    kind_separable: bool = Field(
        description="Whether searched and cited can be told apart in this corpus. False for analyst, where only "
        "retrieved is known."
    )


class UseReportCandidatesOut(BaseModel):
    same_topic: int = Field(description="In a Conversation Topic where the item was cited in another conversation.")
    entity_terms: int = Field(
        description="The conversation's task summary names one of the item's entities or title terms."
    )
    either: int


class UseReportItemOut(BaseModel):
    item_id: str
    title: str
    revision: int
    token_estimate: int = Field(description="Tokens the item costs each time it is loaded.")
    loaded: int = Field(description="Conversations it was delivered into.")
    retrieved: int = Field(description="Conversations with a retrieved row: returned by a search or cited.")
    searched: int | None = Field(
        description="Chat conversations whose search returned it but whose answers never cited it."
    )
    cited: int | None = Field(description="Chat conversations whose answer cited it in its sources.")
    retrieved_unsplit: int = Field(
        description="Analyst conversations with a retrieved row; searched and cited are not separable there."
    )
    loaded_and_cited: int | None
    loaded_not_cited: int | None = Field(description="Chat conversations it was loaded into and never cited in.")
    cited_without_load: int | None
    context_tokens: int = Field(description="token_estimate times loaded.")
    success_rate_when_loaded: float | None = Field(description="Null under 10 conversations.")
    success_rate_when_cited: float | None = Field(description="Null under 10 conversations.")
    candidate_misses: UseReportCandidatesOut | None = Field(
        description="Conversations the item could have reached but was neither loaded into nor cited in. "
        "Candidates, not confirmed."
    )


class UseReportTotalsOut(BaseModel):
    items_active: int
    conversations_loaded: int
    conversations_retrieved: int
    conversations_searched: int | None
    conversations_cited: int | None
    conversations_retrieved_unsplit: int
    loaded_never_cited_share: float | None = Field(
        description="Of chat item-conversation pairs where the item was loaded, the share it was never cited in."
    )
    context_tokens_loaded: int
    budget_tokens: int = Field(description="The organisation share of the memory rules budget per conversation.")
    candidate_misses: int | None
    candidate_misses_label: str


class UseReportOut(BaseModel):
    days: int
    generated_at: str
    transcript_derived: bool = Field(
        description="False when the caller lacks transcript access: searched, cited and candidate counts are null."
    )
    corpora: list[UseReportCorpusOut]
    totals: UseReportTotalsOut
    items: list[UseReportItemOut] = Field(description="Active organisation items, most loaded first.")


@router.get("/use-report", response_model=UseReportOut)
def memory_use_report(
    days: int = Query(30, ge=1, le=90),
    _user: dict = Depends(require_admin),
) -> UseReportOut:
    """Whether approved memory items are used when they apply, over the last `days` days of conversations session analysis has analysed: per active organisation item, the conversations it was loaded into, searched for and cited in, the context it cost, and candidate misses, conversations it could have reached where it was neither loaded nor cited and whose Topic or task summary matches it. Candidates are not confirmed. Searched and cited are told apart only in chat; analyst conversations report `retrieved_unsplit`. Counts and item titles only. Without transcript access the searched, cited and candidate counts are null. `404` while the `memory_use_report` switch is off. Admin only."""
    from app.auth.super_admin import reads_transcript_derived
    from app.switches import switch_value
    from src.corporate_memory.use_report import compute_use_report

    if not switch_value("memory_use_report"):
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    body = compute_use_report(days, datetime.now(UTC), transcripts=reads_transcript_derived(_user))
    return UseReportOut(**body)


class UseJudgeBody(BaseModel):
    days: int = Field(default=30, ge=1, le=90, description="Conversations started in the last `days` days.")
    max_usd: float = Field(gt=0, le=50, description="The run stops before any call that would take it past this.")
    confirm: bool = Field(default=False, description="True starts a real run, which spends money.")


class UseJudgeEstimateOut(BaseModel):
    days: int
    model: str = Field(description="The session analysis model the run would call; empty when it cannot be resolved.")
    conversations: int
    calls: int
    pairs: int = Field(description="Item and conversation pairs the run would judge.")
    estimated_usd_ceiling: float = Field(
        description="Every call's first attempt priced at its upper bound: one token per byte sent plus framing, "
        "and the full output allowance."
    )
    max_usd: float
    fits_cap: bool


class UseJudgeStartedOut(BaseModel):
    started: bool
    job_id: str | None
    deduped: bool
    estimate: UseJudgeEstimateOut


class UseJudgeRunOut(BaseModel):
    job_id: str
    status: str
    days: int | None
    max_usd: float | None
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    error: str | None
    result: dict | None = Field(
        description="Once done: calls planned, made and failed, spent_usd (actual cost, or the ceiling for calls priced by estimate), why it stopped, and per item "
        "judged_loaded, applied_when_loaded, used_when_loaded, judged_candidates, confirmed_misses and unanswered."
    )


def _require_use_judge() -> None:
    from app.switches import switch_value

    if not switch_value("memory_use_judge"):
        raise HTTPException(status_code=404, detail={"error": "not_found"})


@router.post(
    "/use-report/judge",
    response_model=UseJudgeStartedOut,
    responses={202: {"description": "A real run was queued: follow it with GET /use-report/judge/{job_id}."}},
)
def start_memory_use_judge(
    body: UseJudgeBody,
    response: Response,
    admin: dict = Depends(require_super_admin),
    _switch: None = Depends(_require_use_judge),
) -> UseJudgeStartedOut:
    """Price, and with `confirm` start, the memory use judge: one paid run that asks the session analysis model, per chat conversation of the last `days` days, whether each approved item that was loaded but not cited, or that the use report counts as a candidate miss, applied to the task and was used in the final answer.

    Without `confirm` it only counts the calls and prices each first attempt at its upper bound; no model is called. With `confirm: true` it queues one background run and answers 202 with the job id. The run sends the facet task summary, the final answer (capped) and the item statements, never a full transcript or a private conversation, makes one attempt on one model per call (a cascade or fallback model is refused) and stops before any call whose upper-bound cost, added to the actual cost spent so far, would take it past `max_usd`, records its calls in the LLM ledger under purpose `memory_use_judge`, writes nothing to memory and keeps only per-item counts. Super admin only, Postgres only (typed 501 otherwise), `404` while the `memory_use_judge` switch is off, `409 nothing_to_judge` when no conversation qualifies.
    """
    from app.worker.registry import job_max_attempts
    from src.corporate_memory import use_judge
    from src.repositories import jobs_repo

    now = datetime.now(UTC)
    estimate = use_judge.estimate(body.days, now, body.max_usd)
    job_id: str | None = None
    deduped = False
    if body.confirm:
        if not estimate["calls"]:
            raise HTTPException(
                status_code=409,
                detail={"code": "nothing_to_judge", "message": "no conversation in the window has an item to judge"},
            )
        job = jobs_repo().enqueue(
            use_judge.JOB_KIND,
            {"days": body.days, "max_usd": body.max_usd},
            max_attempts=job_max_attempts(use_judge.JOB_KIND),
            idempotency_key=f"{use_judge.JOB_KIND}:{body.days}:{body.max_usd}:{now.date().isoformat()}",
        )
        if job is None:
            raise HTTPException(status_code=503, detail={"code": "enqueue_failed", "message": "the run was not queued"})
        job_id = str(job["id"])
        deduped = bool(job.get("deduped"))
        response.status_code = 202
    log_safe(
        user_id=admin.get("id"),
        action="memory.use_judge",
        resource="memory_use_judge",
        params={
            "days": body.days,
            "max_usd": body.max_usd,
            "calls": estimate["calls"],
            "confirmed": body.confirm,
            "job_id": job_id,
            "deduped": deduped,
        },
        result="success",
    )
    return UseJudgeStartedOut(
        started=body.confirm, job_id=job_id, deduped=deduped, estimate=UseJudgeEstimateOut(**estimate)
    )


@router.get("/use-report/judge/{job_id}", response_model=UseJudgeRunOut)
def get_memory_use_judge_run(
    job_id: str = Path(max_length=100),
    admin: dict = Depends(require_super_admin),
    _switch: None = Depends(_require_use_judge),
) -> UseJudgeRunOut:
    """The state and, once it is done, the per-item counts of one memory use judge run started by `POST /use-report/judge`. It holds counts and item titles only. Only a read of a finished run is audited. Super admin only, `404` while the `memory_use_judge` switch is off and `404 memory_use_judge_run_not_found` for an id that is not such a run."""
    from src.corporate_memory import use_judge
    from src.repositories import jobs_repo

    job = jobs_repo().get(job_id)
    if job is None or job.get("kind") != use_judge.JOB_KIND:
        raise HTTPException(
            status_code=404,
            detail={"code": "memory_use_judge_run_not_found", "message": "no memory use judge run has that id"},
        )
    if job["status"] in ("done", "failed"):
        log_safe(
            user_id=admin.get("id"),
            action="memory.use_judge_result",
            resource=f"job:{job['id']}",
            params={"status": job["status"]},
            result="success",
        )
    payload = job.get("payload_json") or {}

    def _when(value: object) -> str | None:
        return value.isoformat() if isinstance(value, datetime) else None

    return UseJudgeRunOut(
        job_id=str(job["id"]),
        status=job["status"],
        days=payload.get("days"),
        max_usd=payload.get("max_usd"),
        created_at=_when(job.get("created_at")),
        started_at=_when(job.get("started_at")),
        finished_at=_when(job.get("finished_at")),
        error=job.get("error"),
        result=payload.get("result"),
    )
