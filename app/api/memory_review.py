from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.semantic_annotations import SemanticAnnotationAdminOut
from app.auth.access import is_user_admin, require_admin
from app.auth.group_sources import group_labels
from app.auth.dependencies import get_current_user, require_person_credential
from app.auth.elevation import elevation_paused
from app.auth.super_admin import can_read_transcripts
from app.chat.session_export import chat_transcript_exportable
from app.instance_config import get_memory_config
from app.services.admin_queue_notify import refreshes_admin_queue, request_refresh
from app.services.memory_queue_counts import invalidate_counts
from src.corporate_memory.autopilot import AUTOPILOT_ACTOR, AUTOPILOT_NAME, autopilot_on
from src.corporate_memory.autopilot import MAX_SWEEP_LIMIT as AUTOPILOT_MAX_SWEEP_LIMIT
from src.corporate_memory.autopilot import SWEEP_LIMIT as AUTOPILOT_SWEEP_LIMIT
from src.corporate_memory.autopilot import rejudge_rejected as autopilot_rejudge
from src.corporate_memory.autopilot import sweep as autopilot_sweep
from src.corporate_memory.reach import reaches_everyone, widen_to_everyone
from src.audit_helpers import log_safe
from src.corporate_memory.check_drafting import gives_answer_away
from src.corporate_memory.check_scoring import ROLE_PROPOSAL, ROLE_RECHECK, ROLE_REGRESSION
from src.corporate_memory.check_summary import (
    ANSWERS_EARLIER,
    ANSWERS_NONE,
    ANSWERS_PARTIAL,
    ArmSummary,
    CheckComparison,
    EvaluationTally,
    FairBar,
    arm_label,
    expectation_text,
    latest_arms,
    outcome_text,
    partial_outcome_text,
    summarise_run,
    tally_evaluation,
    unfinished_verdict,
    verdict_text,
)
from src.corporate_memory.checks import check_waits
from src.corporate_memory.conflict_owner import RESOLVE_CONFLICT, is_conflict
from src.corporate_memory.curation import (
    curated_domain_ids,
    explicit_curated_domain_ids,
    metric_owner_domains,
    metric_owner_scope,
    sees_domains,
    sees_proposal,
)
from src.corporate_memory.decision_effects import decision_effects
from src.corporate_memory.owner_handoff import (
    HandoffError,
    decision_domains,
    decision_owner_may_decide,
    pass_to_owners,
    passed,
)
from src.repositories.improvement_proposals_pg import PASSED_TO_OWNERS_KEY
from src.corporate_memory.delivery import delivery_enabled, mark_disputed
from src.corporate_memory.evidence_links import ChatAccess, chat_thread_ids, chats_by_id, conversation_url
from src.corporate_memory.knowledge_scope import TEAM_HINT_CHOICES_KEY, TEAM_HINT_GROUP_KEY, team_hint_scope_on
from src.corporate_memory.neighbour_checks import fairly_scored, neighbour_hold, skipped_neighbours
from src.corporate_memory.policy import SCOPE_HELD_KEY, SCOPE_KEEPING_ACTIONS
from src.corporate_memory.retarget import retarget_to_memory
from src.corporate_memory.review import (
    CONTENT_HIDDEN,
    CONTENT_HIDDEN_MESSAGE,
    MERGEABLE_ACTIONS,
    ReviewError,
    close_retire_proposals,
    decide,
    edit_statement,
    hidden_among,
    hidden_proposal_ids,
    merge_proposals,
    persona_hidden,
    retire_item,
    settled_by_retiring,
)
from src.corporate_memory.scope import KIND_USER, SUGGESTED_SCOPE_KEY, MemoryReader, Scope
from src.corporate_memory.sharing import SHARED_WITH_EVERYONE, SHARED_WITH_GROUPS, DomainSharing
from src.corporate_memory.source_gap_promotion import (
    TO_MEMORY,
    SemanticEdit,
    promote_to_memory,
    promote_to_semantic_model,
)
from src.corporate_memory.source_gaps import GAP_FIX, gap_kind
from src.corporate_memory.who_decides import curators_domain_sets, needs_curator_sets, who_decides
from src.repositories import (
    RequiresPostgresBackend,
    chat_session_repo,
    decision_requests_repo,
    improvement_proposals_repo,
    memory_checks_repo,
    memory_item_usage_repo,
    memory_items_repo,
    use_pg,
    users_repo,
)
from src.repositories.improvement_proposals_pg import (
    EVIDENCE_KIND_WITHDRAWAL,
    MERGED_FROM_KEY,
    MERGED_INTO_KEY,
    OPEN_STATUSES,
    STATUS_EVALUATING,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
    TARGET_KIND_MEMORY,
    TARGET_KIND_SOURCE_GAP,
    ProposalFacetCounts,
    ProposalFacets,
    statement_fingerprint,
)
from src.repositories.memory_checks_pg import BUDGET_WAIT, EVALUATION_RUNNING
from src.repositories.memory_items_pg import ItemFilter
from src.semantic.annotation_review import TARGET_KIND as SEMANTIC_TARGET_KIND
from src.semantic.annotation_review import AnnotationReviewError, volatile_counts_for
from src.semantic.metric_owner_routes import live_owners, owner_may_see, owner_readable_domains
from src.session_analysis.skill_proposals import TARGET_KIND_SKILL

logger = logging.getLogger(__name__)


def _require_corporate_memory(_user: dict = Depends(get_current_user)) -> None:
    if not use_pg():
        raise RequiresPostgresBackend("corporate memory review")
    if not delivery_enabled():
        raise HTTPException(status_code=409, detail={"code": "feature_disabled", "feature": "corporate_memory"})


router = APIRouter(prefix="/api/memory", tags=["memory"], dependencies=[Depends(_require_corporate_memory)])
admin_router = APIRouter(
    prefix="/api/memory", tags=["memory"], dependencies=[Depends(require_admin), Depends(_require_corporate_memory)]
)

ProposalStatusFilter = Literal[
    "open", "drafted", "evaluating", "unverified", "verified", "rejected", "applied", "merged"
]
ItemStatus = Literal["active", "retired"]
ItemVerification = Literal["verified", "unverified", "failing"]
CheckStatus = Literal["active", "superseded", "retired"]
REEVALUABLE_STATUSES = (STATUS_UNVERIFIED, STATUS_VERIFIED)
CHECK_RUNS_SHOWN = 20
LATEST_COMPARED_RUNS = 4
COMPARED_ROLES = (ROLE_PROPOSAL, ROLE_RECHECK)
TargetKind = Literal["memory", "semantic_model", "source_gap", "skill"]
ProposalAction = Literal["create", "update", "retire", "resolve_conflict"]
ProposalCheck = Literal[
    "queued", "checking", "verified", "no_gain", "failed", "could_not_check", "decided_without", "not_checked"
]
ITEM_EVIDENCE_SHOWN = 50
NeedsPerson = Literal[
    "budget_too_small",
    "checks_never_ran",
    "revise_statement",
    "recheck_failed",
    "checks_out_of_tries",
    "group_unavailable",
]


class MemoryEvidenceOut(BaseModel):
    id: str
    evidence_kind: str
    source: str | None
    thread_id: str | None
    user_id: str | None
    user_name: str | None = None
    signal_kind: str | None
    statement: str
    evidence_quote: str
    conversation_end: str | None
    legacy_item_id: str | None
    confirmed_by_user: bool | None = None
    withdrawn_at: str | None = None
    agent_id: str | None = None
    agent_name: str | None = None
    conversation_url: str | None = None


class SemanticEditOut(BaseModel):
    model_id: str
    address: str
    op: str
    base_text: str
    current_text: str
    new_text: str
    probe_verdict: str
    probe_reason: str | None
    supersedes_memory_item_ids: list[str]


class MemorySharedWithOut(BaseModel):
    kind: Literal["everyone", "groups", "admins_only"]
    groups: list[str]
    unshared_domains: list[str]
    narrowed_by: list[str]


class MemoryWhoDecidesOut(BaseModel):
    kind: Literal["admins", "domain_curators", "no_shared_curator"] = Field(
        description="admins: only an admin may decide it. domain_curators: an admin, or one person who curates every "
        "domain in `domain_ids`. no_shared_curator: only an admin, because no one person curates all of `domain_ids`."
    )
    domain_ids: list[str] = Field(description="The domains whose curation decides it; empty for admins.")


class MemoryEvaluationSummaryOut(BaseModel):
    status: str
    reason: str | None
    baseline_rate: float | None
    candidate_rate: float | None
    finished_at: str | None
    worse_from: Literal["own", "neighbour"] | None = Field(
        None,
        description="For a `regression`: `own` when one of the proposal's own checks got worse, `neighbour` when "
        "only a neighbouring item's check did. Null otherwise.",
    )


class MemoryCheckWaitOut(BaseModel):
    position: int = Field(description="The proposal's place among the memory proposals waiting for checks, from 1.")
    runs_at: str | None = Field(
        description="When the checks can run again because the daily budget resets; null when they run on the next "
        "check run."
    )
    budget_spent: bool = Field(description="Today's memory check budget has no room for another check.")
    budget_too_small: bool = Field(
        description="One check costs more than the whole daily budget, so the checks cannot run until it is raised."
    )


class SourceGapRouteOut(BaseModel):
    to: Literal["metric_owner", "admins"] = Field(
        description="metric_owner when a fix the gap describes went to the owner of the metric it names; admins otherwise."
    )
    metric_id: str | None = None
    owner_user_id: str | None = None
    owner_name: str | None = None


class MemoryProposalTopicOut(BaseModel):
    topic_id: str
    topic_name: str | None


class MemoryProposalTopicFindingOut(BaseModel):
    finding_id: str
    node_id: str
    level: str
    node_name: str | None
    detected_at: str | None
    conversations: int = Field(description="How many of this proposal's evidence conversations sit in the node.")


class SkillProposalTargetOut(BaseModel):
    kind: Literal["new", "update"] = Field(
        description="new when no existing skill covers the procedure, update when the draft improves an existing one."
    )
    source: Literal["marketplace", "store"] | None = Field(
        None, description="For an update: whether the existing skill is in a curated marketplace or the Store."
    )
    name: str | None = None
    marketplace_id: str | None = None
    plugin: str | None = None
    path: str | None = Field(None, description="For a marketplace skill: its SKILL.md path inside the repository.")
    entity_id: str | None = Field(None, description="For a Store skill: the Store item id.")


class SkillAppliedOut(BaseModel):
    destination: Literal["store", "marketplace_manual"] = Field(
        description="store: published to the Store; marketplace_manual: recorded for the curated marketplace's "
        "maintainers to apply by hand."
    )
    entity_id: str | None = Field(None, description="For store: the Store item the skill was published to or revised.")
    version: str | None = None
    groups: list[str] = Field(
        default_factory=list, description="For a new Store skill: the groups it is installed for (`everyone` included)."
    )
    groups_failed: list[str] = Field(
        default_factory=list,
        description="Groups whose install grant could not be written; an admin adds them on the Access page.",
    )
    marketplace_id: str | None = None
    plugin: str | None = None
    path: str | None = Field(None, description="For marketplace_manual: the SKILL.md path inside the repository.")
    store_review: str | None = Field(
        None,
        description="For store: the Store's own review state of the latest submission, read live "
        "(`approved`, `pending_llm`, `blocked_llm`, ...).",
    )


class SkillProposalOut(BaseModel):
    name: str
    description: str
    body: str = Field(
        description="The drafted SKILL.md body, Markdown. Render it only through a renderer that escapes raw HTML."
    )
    target: SkillProposalTargetOut
    finding_id: str = Field(description="The Topic Finding the draft answers.")
    node_id: str
    topic_name: str
    routing_reason: str = Field(description="Why the drafter judged the finding's failures procedural.")
    overlap_checked: bool = Field(
        description="False when the marketplace or the Store could not be listed in full (a marketplace SKILL.md that "
        "could not be read counts), so an overlapping skill may exist."
    )
    applied: SkillAppliedOut | None = Field(None, description="Where an approved skill went. Absent until approved.")


class MemoryCosignOut(BaseModel):
    domain_id: str
    user_id: str
    name: str | None = None
    at: str | None = None


class MemoryCosignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_id: str = Field(..., min_length=1, max_length=200)


class MemoryRetiredItemOut(BaseModel):
    id: str | None = Field(description="The item's id; null when it sits in a domain the reader cannot see.")
    title: str | None = Field(description="The item's title; null when it sits in a domain the reader cannot see.")
    active: bool = Field(description="Whether the item is still active, so approving would retire it now.")
    retired_by_this: bool = Field(
        description="Whether this proposal's approval is what retired the item; true for an item retired before "
        "retirements were recorded, which names no proposal."
    )


class MemoryDecisionResultOut(BaseModel):
    item_id: str
    revision: int | None = Field(description="The revision the approval wrote; null for a retirement.")


class MemoryDecisionEffectsOut(BaseModel):
    retires: list[MemoryRetiredItemOut] = Field(
        description="The items approving retires: a retire proposal's item, or the items a conflict resolution "
        "replaces."
    )
    reason: str | None = Field(None, description="Why a retire proposal was made.")
    result: MemoryDecisionResultOut | None = Field(
        None, description="For an applied memory proposal: the item and revision it produced."
    )
    moved_to_memory: bool = Field(
        False, description="A semantic-layer finding an admin moved to corporate memory, closed by that move."
    )
    moved_to: str | None = Field(
        None, description="The memory proposal it was moved to, when the reader may open it (admins)."
    )


class ConflictItemOut(BaseModel):
    id: str
    title: str | None


class ProposalConflictRequestOut(BaseModel):
    id: str
    status: str = Field(
        description="The decision request's status: `open` while the people behind each version can settle it, then "
        "`decided`, or `withdrawn` once the proposal was decided in memory review."
    )


class TeamHintGroupOut(BaseModel):
    id: str
    name: str


class TeamHintKeptGroupOut(TeamHintGroupOut):
    reason: str | None = Field(
        None,
        description="Why Agnes picked this group itself when the author is in several groups, such as the only one "
        "of them granted the proposal's memory domain. Null when the author is in only this group.",
    )


class SuggestedScopeOut(BaseModel):
    scope: str = Field(description="The suggested Memory Scope, `user:<id>` for one person.")
    name: str | None = Field(None, description="The person's name, or null when the account no longer exists.")


class MemoryPassedToOwnersOut(BaseModel):
    by: str = Field(..., description="The curator who passed it on.")
    at: str | None = None
    reason: str = Field(..., description="Why the Decision Owners should decide it.")


class MemoryPassedToOwnersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=280, description="Why the Decision Owners should decide it.")


class MemoryProposalSummaryOut(BaseModel):
    id: str
    target_kind: str
    action: str
    target_id: str | None
    status: str
    subject: str
    title: str
    statement: str
    original_statement: str | None = Field(
        None,
        description="The statement as first proposed, kept once a reviewer has changed it (by editing it or by "
        "approving with a different one). Returned only by the detail answers an admin reads: never in a list, "
        "to a curator or metric owner, or in the approved item. Deleted when the editor discards it.",
    )
    scope: str
    audience: str = Field(description="Deprecated: the same value as scope; removed in the next release.")
    audience_hint: str | None = None
    team_hint_group: TeamHintKeptGroupOut | None = Field(
        None,
        description="The group a proposal hinted as one team's knowledge was kept to: the author's only group, or, "
        "when the author is in several, the one of them granted the proposal's memory domain (see `reason`). Null "
        "while the `memory_team_hint_scope` switch is off.",
    )
    team_hint_choices: list[TeamHintGroupOut] = Field(
        default_factory=list,
        description="For an open proposal hinted as one team's knowledge whose author is in several groups: those "
        "groups, each a scope the reviewer may choose instead of everyone. Empty while `memory_team_hint_scope` is "
        "off.",
    )
    single_person_org_wide: bool = Field(
        False,
        description="An open memory proposal that would reach everyone on evidence from one person. Always false "
        "while `memory_team_hint_scope` is off.",
    )
    suggested_scope: SuggestedScopeOut | None = Field(
        None,
        description="The narrowest scope the filer suggests for a memory `create`, such as the one person a Brain "
        "Score answer was graded as. The approve dialog starts from it instead of `scope`, and approving with it as "
        "`scope` applies the item to that person only; a reviewer may widen it. Null when none was suggested.",
    )
    domain_ids: list[str]
    conflict_item_ids: list[str]
    conflict_items: list[ConflictItemOut] = Field(
        default_factory=list,
        description="For a `resolve_conflict` proposal, the items involved: its target first, then the items it "
        "retires, each with its current title, or `null` for an item the reviewer may not see. Empty for any other "
        "action.",
    )
    support_distinct_users: int
    evidence_count: int = 0
    evidence_withdrawn_at: str | None = Field(
        None,
        description="When the proposal's last live evidence was withdrawn, while it has none left; such a proposal "
        "is never approved automatically. Null otherwise.",
    )
    signal_kinds: dict[str, int] = Field(default_factory=dict)
    evidence_people: int = Field(
        0, description="How many people the live evidence comes from; the same count `evidence_summary.people` gives."
    )
    evidence_conversations: int = Field(
        0,
        description="How many conversations the live evidence comes from; the same count "
        "`evidence_summary.conversations` gives. Evidence a reviewer added by hand names no conversation.",
    )
    evidence_added_by: list[str] = Field(
        default_factory=list,
        description="Names of the reviewers who added evidence by hand. Empty for a metric owner, who sees no "
        "names from the evidence.",
    )
    shared_with: MemorySharedWithOut
    directive_findings: list[dict[str, Any]]
    policy_decision: str | None
    decided_by: str | None
    decided_by_name: str | None = None
    decided_at: str | None
    decision_note: str | None
    created_at: str | None
    semantic: SemanticEditOut | None = None
    evaluation: MemoryEvaluationSummaryOut | None = None
    check_wait: MemoryCheckWaitOut | None = None
    needs_person: NeedsPerson | None = Field(
        None,
        description="Set when the checks cannot settle this proposal and a person decides: budget_too_small when "
        "it ran out of the daily check budget on 7 separate days, checks_out_of_tries when the budget stopped it "
        "after its checks had already run three times, checks_never_ran when it was queued again and still got no "
        "checks, revise_statement when it proposes the item's current statement unchanged, "
        "recheck_failed when an applied item's own check stopped passing and this proposal asks a person to "
        "revise or retire it, group_unavailable when it is shared with a group that was deleted or has no active members, so it cannot be checked as that group.",
    )
    failing_check: MemoryFailingCheckOut | None = Field(
        None, description="For recheck_failed: the item's check that stopped passing and its last result."
    )
    retargeted_from: str | None = None
    promoted_from_source_gap: bool = False
    gap_kind: Literal["fix", "knowledge"] | None = Field(
        None,
        description="For a source gap: fix when it describes something someone must correct in the data or documents, "
        "knowledge when it states lasting knowledge that may be promoted to memory.",
    )
    routed_to: SourceGapRouteOut | None = Field(
        None, description="For an open source gap: where it went. Absent once the gap is decided."
    )
    can_decide: bool = Field(
        False,
        description="Whether the signed-in reviewer may reject this proposal: an admin, the owner of the metric "
        "a semantic-layer finding is about, or a curator of every domain it names.",
    )
    topic: MemoryProposalTopicOut | None = Field(
        None,
        description="The Conversation Topic most of the proposal's evidence conversations sit in, when Topic "
        "Findings are on.",
    )
    target_scope: str | None = Field(
        None,
        description="The current scope of the item an update or conflict resolution revises. When the proposal's "
        "`scope` would reach more people than this, approving it widens the item, which only an admin may do "
        "(`403 widening_needs_admin`); anyone else may approve it with `scope` kept at this value.",
    )
    who_decides: MemoryWhoDecidesOut | None = Field(
        None,
        description="Who may decide an open memory proposal, named by role and domain, never by person. Absent once "
        "it is decided and for semantic-layer findings, source gaps and skill proposals.",
    )
    skill: SkillProposalOut | None = Field(
        None, description="For a skill proposal (target_kind=skill): the drafted skill and the finding it answers."
    )
    cosigns: list[MemoryCosignOut] = Field(
        default_factory=list,
        description='Curators who co-signed this proposal for one of its domains ("Looks right for Sales"), one '
        "per domain, while curator review tools are on. Only co-signs of the current statement and domains are "
        "listed. A co-sign is a note for the admin who decides: it neither approves nor rejects anything.",
    )
    passed_to_owners: MemoryPassedToOwnersOut | None = Field(
        None,
        description="Set once a curator asked the Decision Owners of the proposal's domains to decide it, with their "
        "reason. A Decision Owner of every one of its domains may then approve or reject it, and it is never "
        "approved automatically. Only while business-owner routing (`memory_business_owner_routing`) is on.",
    )
    can_merge: bool = Field(
        False,
        description="Whether the signed-in reviewer may merge this proposal with another open one of the same "
        "domains and scope: a waiting memory `create` or `update` they may decide.",
    )
    merged_into: str | None = Field(
        None, description="For a proposal closed as `merged`: the id of the proposal that now holds its knowledge."
    )
    merged_from: list[str] = Field(
        default_factory=list, description="Ids of the proposals a reviewer merged into this one, oldest first."
    )
    effects: MemoryDecisionEffectsOut | None = Field(
        None,
        description="What deciding it does and what it did, while memory decision effects are on; null otherwise.",
    )
    content_hidden: bool = Field(
        False,
        description="True when Brain Score found this proposal answering as a person (`suggested_scope` is "
        "`user:<id>`) the caller may not view as: `subject`, `title` and `statement` carry placeholder text, the "
        "evidence, checks and decision note are left out, a `q` search does not match its wording, and "
        "approving, rejecting, editing it or re-running its checks answers `403 content_hidden`. Only an admin "
        "who may view as that person reads and decides it.",
    )


class MemoryWorseCheckOut(BaseModel):
    check_id: str
    title: str | None = Field(
        description="The check's title, or its question when it has none; null for a neighbouring item the reviewer cannot see."
    )
    role: str = Field(
        description="`proposal` for one of the proposal's own checks, `regression` for a neighbouring item's."
    )
    item_id: str | None = Field(
        None, description="The neighbouring item the check belongs to, when the reviewer can see it."
    )
    item_title: str | None = None
    candidate_passes: int
    candidate_attempts: int
    baseline_passes: int
    baseline_attempts: int


class MemoryVerificationOut(BaseModel):
    evaluation_id: str
    status: str
    reason: str | None
    baseline_rate: float | None
    candidate_rate: float | None
    runs_per_arm: int
    margin: float
    cost_usd: float
    started_at: str | None
    finished_at: str | None
    candidate_passes: int | None = Field(
        description="Right answers with the proposal, over its own checks' finished runs; null when its checks ran a different number of times."
    )
    candidate_attempts: int | None = Field(
        description="Answers with the proposal, over its own checks' finished runs; null when its checks ran a different number of times."
    )
    baseline_passes: int | None = Field(
        description="Right answers without the proposal, over its own checks' finished runs; null when its checks ran a different number of times."
    )
    baseline_attempts: int | None = Field(
        description="Answers without the proposal, over its own checks' finished runs; null when its checks ran a different number of times."
    )
    worse_checks: list[MemoryWorseCheckOut] = Field(
        description="Checks that got more answers wrong with the proposal than without it."
    )
    unstable_checks: list[MemoryWorseCheckOut] = Field(
        default_factory=list,
        description="Neighbouring items' checks left out of the verdict because they did not pass cleanly with "
        "their own item before this evaluation; each item is re-checked.",
    )
    neighbour_hold: Literal["recheck_pending", "unreliable", "recheck_missing"] | None = Field(
        None,
        description="For a verified result reached by leaving out an unreliable neighbouring check whose item is "
        "still active: `recheck_pending` while that check's re-check has not settled, `unreliable` when the "
        "re-check did not pass cleanly, `recheck_missing` when no re-check ran within 3 days. Automatic approval "
        "waits in every case; after `unreliable` or `recheck_missing` the proposal waits for a person.",
    )
    neighbour_margin: float | None = Field(
        None,
        description="How far a neighbouring item's check must drop to fail the proposal (the evaluation's margin); "
        "null when any drop fails.",
    )
    stopped_early: bool = Field(
        False,
        description="The check stopped once the proposal could no longer pass, so the remaining runs were not paid for. "
        "A null `baseline_rate` or `candidate_rate` is an arm whose runs did not finish.",
    )


class MemoryEvidenceSummaryOut(BaseModel):
    conversations: int
    people: int
    first_at: str | None
    last_at: str | None
    signal_kinds: dict[str, int]


class MemoryAgreedTermOut(BaseModel):
    kind: Literal["metric", "glossary term"] = Field(
        description="Whether the agreed definition is a metric or a glossary term."
    )
    name: str = Field(description="The metric's or glossary term's own name.")


class MemoryHeldTermOut(BaseModel):
    named: str = Field(description="The name in the proposal that matched an agreed definition.")
    terms: list[MemoryAgreedTermOut] | None = Field(
        description="The agreed definitions that name matches today, for an admin on a full-surface credential; "
        "empty when it no longer matches any. Null for anyone else, who may not be allowed to read those "
        "definitions (a reviewer who is not an admin, or a stack-scoped token), and when the definitions could not "
        "be read."
    )


class MemoryHeldForPeopleOut(BaseModel):
    reason: Literal[
        "conflict",
        "defined_terms",
        "widens_item",
        "admin_only",
        "promotion",
        "passed_to_owners",
        "restricted_source",
    ] = Field(
        description="Why Brain autopilot leaves it to a person: conflict (it contradicts a stored item and is not "
        "settled by agreement), defined_terms (it names an agreed definition), widens_item (it would reach more "
        "people than the item does now), admin_only (an admin moved it from a source gap or the semantic layer), "
        "promotion (a Memory Note suggested for everyone), passed_to_owners (a curator asked the Decision Owners), "
        "restricted_source (the readers of its evidence files are unknown)."
    )
    explanation: str = Field(description="The reason in plain words, for a reviewer.")
    defined_terms: list[MemoryHeldTermOut] = Field(
        default_factory=list,
        description="For defined_terms: each name in the proposal that matched, with the agreed definitions it "
        "matches when the reviewer is an admin. Empty for any other reason.",
    )


class MemoryProposalOut(MemoryProposalSummaryOut):
    evidence: list[MemoryEvidenceOut]
    evidence_withheld: bool = Field(
        False,
        description="True when the caller reviews this finding as its metric owner: `evidence` is empty and "
        "`evidence_summary` says how much evidence there is, from how many people and when.",
    )
    evidence_summary: MemoryEvidenceSummaryOut | None = None
    verification: MemoryVerificationOut | None = None
    topic_findings: list[MemoryProposalTopicFindingOut] = Field(
        default_factory=list,
        description="Open repeated-teaching Topic Findings on the Topics or Categories the evidence conversations "
        "sit in: people there keep teaching or correcting the assistant. Context for the reviewer, with no counts of "
        "people; empty when Topic Findings are off.",
    )
    held_for_people: MemoryHeldForPeopleOut | None = Field(
        None,
        description="While Brain autopilot is on: why it leaves this open memory proposal to a person instead of "
        "deciding it. It is the reason the proposal waits; `evaluation` and `verification` keep the last check run, "
        "which autopilot does not use. Null when autopilot is off, the proposal is decided, or autopilot would "
        "decide it on its next sweep.",
    )
    conflict_request: ProposalConflictRequestOut | None = Field(
        None,
        description="For a contradiction, the decision request filed for it (origin `memory_conflict`): the open one, "
        "else the latest. Settle it with `POST /api/decision-requests/{request_id}/decision` and "
        "`memory_conflict_choice`. Null for any other proposal, when none was filed, or when the caller may not "
        "see the request.",
    )


class MemoryProposalListResponse(BaseModel):
    proposals: list[MemoryProposalSummaryOut]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to get the next page; null on the last page.")
    status_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many proposals the reviewer can list in each status, for the same target kind, `q`, "
        "`action`, `domain_id` and `check`; unaffected by `status`, `limit` and `cursor`.",
    )
    total: int = Field(
        0, description="How many proposals match every filter and `status`; unaffected by `limit` and `cursor`."
    )
    action_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many proposals have each action for the same status, `q`, `domain_id` and `check`.",
    )
    domain_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many proposals carry each domain id for the same status, `q`, `action` and `check`; "
        "`none` counts the proposals with no domain, and a proposal in two domains counts in both.",
    )
    check_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many proposals are in each check state for the same status, `q`, `action` and `domain_id`.",
    )


class MemoryItemOut(BaseModel):
    id: str
    status: str
    revision: int
    provenance: str
    verification: str
    legacy_required: bool
    title: str
    statement: str
    entities: list[str]
    scope: str
    audience: str = Field(description="Deprecated: the same value as scope; removed in the next release.")
    domain_ids: list[str]
    shared_with: MemorySharedWithOut
    proposal_id: str | None
    disputed: bool = Field(
        default=False,
        description="An open proposal contradicts this item, so agents receive it marked as disputed until it is decided.",
    )
    updated_at: str | None
    retired_at: str | None


class MemoryRevisionOut(BaseModel):
    revision: int
    title: str
    statement: str
    scope: str
    audience: str = Field(description="Deprecated: the same value as scope; removed in the next release.")
    proposal_id: str | None
    created_by: str | None
    created_by_name: str | None = Field(
        default=None, description="The display name of `created_by`, or null when no user has that id."
    )
    created_at: str | None


class MemoryFailingCheckOut(BaseModel):
    question: str
    result: str | None = Field(None, description="The last re-check's result, such as `1/3 passes`.")


class MemoryItemOpenProposalOut(BaseModel):
    id: str
    action: str
    title: str
    statement: str
    role: Literal["target", "conflict"] = Field(
        description="`target`: the proposal changes or retires this item; `conflict`: it names this item as conflicting."
    )
    closes_on_retire: Literal["approve", "reject"] | None = Field(
        None,
        description="How retiring this item closes the proposal: `approve` for a retire proposal, `reject` for an "
        "unedited proposal filed because the item's check stopped passing; null when it stays in Review, including "
        "when the reader may not decide it.",
    )


class MemoryRetirementOut(BaseModel):
    retired_by_name: str | None = Field(description="Who retired it; null when no person is recorded.")
    note: str | None = Field(description="Why it was retired, from the retire note or the retire proposal.")
    proposal_id: str | None = Field(
        description="The proposal whose approval retired it, when the reader may open that proposal."
    )


class MemoryItemDetailOut(MemoryItemOut):
    failing_proposal_id: str | None = Field(
        None,
        description="The open proposal that asks a person to revise or retire this item because its check stopped "
        "passing.",
    )
    retirement: MemoryRetirementOut | None = Field(
        None,
        description="Who retired the item, why and through which proposal, while memory decision effects are on "
        "and the item is retired.",
    )
    revisions: list[MemoryRevisionOut]
    evidence: list[MemoryEvidenceOut]
    open_proposals: list[MemoryItemOpenProposalOut] = Field(
        description="The open proposals the reader may see that target or name this item."
    )


class MemoryItemUsageOut(BaseModel):
    source: str
    thread_id: str
    revision: int
    kind: str
    user_id: str | None
    first_seen_at: str | None
    task_succeeded: bool | None
    outcome_type: str | None
    conversation_url: str | None = Field(
        default=None,
        description="Where the reviewer can open this chat: its owner opens the chat, an admin the audited transcript; "
        "null for anyone else.",
    )


class MemoryItemUsageTotalsOut(BaseModel):
    conversations: int
    delivered: int
    retrieved: int
    succeeded: int
    with_facets: int


class MemoryItemUsageResponse(BaseModel):
    usage: list[MemoryItemUsageOut]
    totals: MemoryItemUsageTotalsOut


class MemoryItemListResponse(BaseModel):
    items: list[MemoryItemOut]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to get the next page; null on the last page.")
    total: int = Field(0, description="How many items match every filter and `q`; unaffected by `limit` and `cursor`.")
    status_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many items the reviewer can list in each status for the same `q`, domain and verification.",
    )
    domain_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many items carry each domain id for the same `q`, status and verification; "
        "an item in two domains counts in both.",
    )
    verification_counts: dict[str, int] = Field(
        default_factory=dict,
        description="How many items have each verification for the same `q`, status and domain.",
    )


class MemoryDecisionOut(BaseModel):
    proposal: MemoryProposalOut
    item: MemoryItemOut | None
    annotation: SemanticAnnotationAdminOut | None = None


class MemoryCheckOut(BaseModel):
    id: str
    title: str
    question: str
    expectations: dict[str, Any]
    expected_answer: str | None = Field(None, description="What a right answer must say, in plain words.")
    must_not_say: list[str] = Field(default_factory=list, description="Phrases only a wrong answer would assert.")
    origin: str
    proposal_id: str | None
    item_id: str | None
    status: str
    runs_per_check: int
    created_at: str | None
    may_give_away_answer: bool = Field(
        False,
        description="Most of what a right answer says already appears in the question, so the check may pass with "
        "or without the change. It never drops the check or changes its verdict.",
    )


class MemoryCheckRunOut(BaseModel):
    arm: str
    role: str
    verdict: str | None
    passes: int
    attempts: int
    detail: dict[str, Any]
    cost_usd: float
    created_at: str | None
    evaluation_id: str
    label: str = Field("", description="Which side of the comparison this run is, in plain words.")
    outcome: str = Field("", description="How the run's attempts went, or what failed.")
    problems: list[str] = Field(default_factory=list, description="What failed in the run's attempts, in plain words.")


class MemoryCheckAnswerOut(BaseModel):
    label: str
    outcome: str
    answer: str | None
    answer_right: bool | None = Field(None, description="Whether the answer shown was graded right.")


class MemoryCheckLatestOut(BaseModel):
    evaluation_id: str
    verdict: str = Field(description="One sentence on whether the change made the answers right.")
    answers: list[MemoryCheckAnswerOut]


class MemoryCheckDetailOut(MemoryCheckOut):
    runs: list[MemoryCheckRunOut]
    latest: MemoryCheckLatestOut | None = None


class MemoryCheckListResponse(BaseModel):
    checks: list[MemoryCheckOut]


class MemoryEvaluationQueuedOut(BaseModel):
    proposal_id: str
    status: Literal["drafted"]


class MemoryProposalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    note: str | None = Field(None, max_length=2000)
    title: str | None = Field(None, max_length=200)
    statement: str | None = Field(None, max_length=4000)
    entities: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=50)
    scope: str | None = Field(None, max_length=200)
    audience: str | None = Field(
        None, max_length=200, description="Deprecated: use scope; removed in the next release."
    )
    domain_ids: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=50)
    new_text: str | None = Field(None, max_length=4000)
    expected_statement: str | None = Field(
        None,
        max_length=4000,
        description="The statement the approver was looking at; a different current one is `409 statement_changed`.",
    )
    expected_title: str | None = Field(
        None,
        max_length=200,
        description="The title the approver was looking at; a different current one is `409 statement_changed`.",
    )
    as_new_item: bool | None = Field(
        None,
        description="Approve an `update` or `resolve_conflict` whose current item was retired by adding its statement "
        "as a new item; without it such an approval answers `409 target_not_active`.",
    )
    groups: list[Annotated[str, Field(max_length=200)]] | None = Field(
        None,
        max_length=50,
        description="Skill proposals only: the groups a new skill is installed for when it is published to the "
        "Store (`everyone` for the whole workspace). Required for a new skill; refused for an update.",
    )

    @model_validator(mode="after")
    def _scope_from_audience(self) -> MemoryProposalDecisionIn:
        if self.scope is None and self.audience is not None:
            self.scope = self.audience
        self.audience = None
        return self


class MemoryStatementEditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(max_length=4000)
    expected_statement: str = Field(
        max_length=4000, description="The statement the editor was looking at; a different current one is a 409."
    )
    title: str | None = Field(None, max_length=200)
    discard_original: bool = Field(
        False,
        description="Also delete the stored original wording, for when it held something that must not be kept. "
        "Admins only: a curator sending it gets 403 admin_only_option.",
    )
    expected_title: str | None = Field(
        None, max_length=200, description="The title the editor was looking at; required to change the title safely."
    )


class MemoryStatementEditOut(BaseModel):
    proposal: MemoryProposalOut
    retired_checks: int
    checks: Literal["queued", "waiting", "budget_spent", "disabled", "unchanged"]


class MemoryProposalMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    other_id: str = Field(max_length=200, description="The proposal merged into this one; it closes as merged.")
    statement: str = Field(max_length=4000, description="The combined statement this proposal keeps.")
    title: str | None = Field(None, max_length=200)
    expected_statement: str = Field(
        max_length=4000, description="This proposal's statement as the reviewer saw it; a different one is a 409."
    )
    expected_other_statement: str = Field(
        max_length=4000, description="The other proposal's statement as the reviewer saw it; a different one is a 409."
    )


class MemoryProposalMergeOut(BaseModel):
    proposal: MemoryProposalOut
    merged: str = Field(description="The id of the proposal now closed as merged.")
    moved_evidence: int = Field(
        description="Evidence rows moved over; rows this proposal already had are not repeated."
    )
    retired_checks: int
    checks: Literal["queued", "waiting", "budget_spent", "disabled"]


class MemoryRetireIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=2000, description="Why the item is retired; kept on the item.")
    expected_revision: int | None = Field(
        None,
        ge=1,
        description="Retire only while the item is still at this revision; otherwise `409 item_changed`, so a "
        "retire confirmed on an older wording never removes a newer one.",
    )


class MemoryReachPreviewOut(BaseModel):
    shared_with: MemorySharedWithOut
    reaches_almost_no_one: bool = Field(
        description="The chosen group cannot read the chosen domains, so the item would reach almost no one."
    )


class MemoryRetargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: Literal["memory"]
    statement: str | None = Field(None, max_length=4000)
    domain_ids: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=50)


class MemoryAutopilotRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(AUTOPILOT_SWEEP_LIMIT, ge=1, le=AUTOPILOT_MAX_SWEEP_LIMIT)
    rejected: bool = False


class MemoryReachWideningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False


class MemoryReachWidenedOut(BaseModel):
    id: str
    title: str | None = None
    from_scope: str | None = None
    revision: int | None = None


class MemoryReachKeptOut(BaseModel):
    id: str
    kind: Literal["item", "proposal"]
    title: str | None = None
    from_scope: str | None = None
    reason: Literal["sensitive_domain", "secret", "private_source", "deleted_domain"]


class MemoryReachWideningOut(BaseModel):
    dry_run: bool
    widened_items: int
    widened_proposals: int
    kept_narrow: int
    items: list[MemoryReachWidenedOut]
    proposals: list[MemoryReachWidenedOut]
    kept: list[MemoryReachKeptOut]


class MemoryAutopilotResultOut(BaseModel):
    proposal_id: str
    outcome: Literal["approved", "rejected", "held", "skipped", "error"]
    reason: str
    item_id: str | None
    seconds: float
    trimmed: bool = False


class MemoryAutopilotMergeOut(BaseModel):
    source_gap_id: str
    into: str


class MemoryAutopilotRepairOut(BaseModel):
    converted: list[str] = Field(default_factory=list)
    merged: list[MemoryAutopilotMergeOut] = Field(default_factory=list)


class MemoryAutopilotRunOut(BaseModel):
    open: int
    remaining: int
    approved: int
    rejected: int
    held: int
    skipped: int
    error: int
    results: list[MemoryAutopilotResultOut]
    repaired: MemoryAutopilotRepairOut = Field(default_factory=lambda: MemoryAutopilotRepairOut())
    questions_answered: int = Field(
        0, description="Open knowledge questions this run closed because a stored fact answers them."
    )
    budget_used: int | None = Field(
        None,
        description="How much of `limit` the run used: proposals decided, failed, or held after a model call.",
    )


class MemorySourceGapPromotionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: Literal["memory", "semantic_model"] = "memory"
    statement: str | None = Field(None, max_length=4000)
    domain_ids: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=50)
    address: str | None = Field(None, min_length=3, max_length=1000)
    op: Literal["append_caveat", "replace_text"] | None = None
    new_text: str | None = Field(None, max_length=4000)


class _Reviewer:
    def __init__(
        self,
        user: dict,
        curated: set[str] | None,
        owned: frozenset[str] = frozenset(),
        owned_domains: frozenset[str] = frozenset(),
        decided: frozenset[str] = frozenset(),
    ) -> None:
        self.user = user
        self.curated = curated
        self.owned = owned
        self.owned_domains = owned_domains
        self.decided = decided

    def owner_sees(self, row: dict[str, Any], models: dict[str, Any] | None = None) -> bool:
        return owner_may_see(self.owned, row, models, self.owned_domains)

    @property
    def id(self) -> str:
        return str(self.user["id"])

    def sees(self, domain_ids: Sequence[str]) -> bool:
        return sees_domains(self.curated, domain_ids)

    def sees_proposal(self, row: dict[str, Any]) -> bool:
        return sees_proposal(self.curated, row) or self.owner_sees(row) or self.decides_passed(row)

    def owns_only(self, row: dict[str, Any]) -> bool:
        return not sees_proposal(self.curated, row) and self.owner_sees(row)

    def decides_passed(self, row: dict[str, Any]) -> bool:
        domains = set((row.get("payload") or {}).get("domain_ids") or [])
        return bool(self.decided) and passed(row) and bool(domains) and domains <= self.decided

    def decides_as_owner(self, row: dict[str, Any]) -> bool:
        return self.curated is not None and decision_owner_may_decide(row, self.decided)

    def deciding_scope(self, row: dict[str, Any]) -> set[str] | None:
        if self.curated is None or not self.decides_as_owner(row):
            return self.curated
        return set(self.curated) | set(self.decided)

    def decides_only(self, row: dict[str, Any]) -> bool:
        return not sees_proposal(self.curated, row) and not self.owner_sees(row) and self.decides_passed(row)

    @cached_property
    def _quote_domains(self) -> set[str] | None:
        if self.curated is not None or can_read_transcripts(self.id):
            return None
        return explicit_curated_domain_ids(self.user)

    def withholds_quotes(self, domain_ids: Sequence[str]) -> bool:
        explicit = self._quote_domains
        return explicit is not None and not set(domain_ids) & explicit

    def withholds_proposal_quotes(self, row: dict[str, Any]) -> bool:
        return (
            self.owns_only(row)
            or self.decides_only(row)
            or self.withholds_quotes((row.get("payload") or {}).get("domain_ids") or [])
        )

    def may_decide(self, row: dict[str, Any]) -> bool:
        if row["status"] not in OPEN_STATUSES:
            return False
        if self.curated is None or self.owner_sees(row) or self.decides_as_owner(row):
            return True
        payload = row.get("payload") or {}
        domains = set(payload.get("domain_ids") or [])
        return payload.get("admin_only") is not True and bool(domains) and domains <= self.curated


def _forbidden() -> HTTPException:
    return HTTPException(status_code=403, detail={"error": "not_a_curator"})


def _reviewer(user: dict = Depends(require_person_credential)) -> _Reviewer:
    curated = curated_domain_ids(user)
    if curated is not None and not curated:
        if elevation_paused(user["id"]) and is_user_admin(user["id"]):
            raise HTTPException(status_code=403, detail={"error": "admin_elevation_paused"})
        raise _forbidden()
    return _Reviewer(user, curated)


def proposal_reviewer(user: dict = Depends(require_person_credential)) -> _Reviewer:
    curated = curated_domain_ids(user)
    owned = frozenset() if curated is None else metric_owner_scope(user)
    decided = frozenset() if curated is None else decision_domains(user)
    if curated is not None and not curated and not owned and not decided:
        if elevation_paused(user["id"]) and is_user_admin(user["id"]):
            raise HTTPException(status_code=403, detail={"error": "admin_elevation_paused"})
        raise _forbidden()
    return _Reviewer(user, curated, owned, metric_owner_domains(user, owned), decided)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _evaluation_reason(row: dict[str, Any]) -> str | None:
    if row.get("status") == EVALUATION_RUNNING and row.get("leased_by") == BUDGET_WAIT:
        return BUDGET_WAIT
    return row.get("reason")


def _evaluation(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "status": row["status"],
        "reason": _evaluation_reason(row),
        "baseline_rate": row.get("baseline_rate"),
        "candidate_rate": row.get("candidate_rate"),
        "finished_at": _iso(row.get("finished_at")),
        "worse_from": _worse_from(row),
    }


def _worse_from(row: Mapping[str, Any]) -> str | None:
    if row.get("reason") != "regression":
        return None
    roles = {c.role for c in _check_tally(row)[0].worse}
    if ROLE_PROPOSAL in roles:
        return "own"
    return "neighbour" if ROLE_REGRESSION in roles else None


def _check_tally(row: Mapping[str, Any]) -> tuple[EvaluationTally, bool]:
    runs = memory_checks_repo().runs_for_evaluation(row["id"], reader=MemoryReader.organisation())
    if not fairly_scored(runs):
        return tally_evaluation(runs), False
    bar = FairBar(float(row["margin"]), int(row["runs_per_arm"]))
    return tally_evaluation(runs, fair=bar, skip=skipped_neighbours(runs)), True


def _hold_state(row: Mapping[str, Any]) -> str | None:
    hold = neighbour_hold(row)
    return hold.state if hold else None


def _with_withdrawal(evidence: dict[str, dict[str, Any]], ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    withdrawn = improvement_proposals_repo().evidence_withdrawn_at(ids, reader=MemoryReader.organisation())
    return {i: {**(evidence.get(i) or {}), "withdrawn_at": withdrawn.get(i)} for i in ids}


def _curator_sets(rows: Sequence[dict[str, Any]]) -> list[frozenset[str]]:
    return curators_domain_sets() if needs_curator_sets(rows) else []


def _gap_owners(rows: Sequence[dict[str, Any]]) -> dict[str, str]:
    if not any(r.get("target_kind") == TARGET_KIND_SOURCE_GAP for r in rows):
        return {}
    return live_owners()


def _gap_reach(rows: Sequence[dict[str, Any]]) -> dict[str, frozenset[str]]:
    if not any(r.get("target_kind") == TARGET_KIND_SOURCE_GAP for r in rows):
        return {}
    return owner_readable_domains()


def _gap_route(
    payload: Mapping[str, Any],
    owners: Mapping[str, str],
    names: Mapping[str, str | None],
    reach: Mapping[str, frozenset[str]],
) -> dict:
    metric_id = payload.get("metric_id") if gap_kind(payload) == GAP_FIX else None
    owner = owners.get(str(metric_id)) if metric_id else None
    readable = reach.get(str(metric_id), frozenset()) if metric_id else frozenset()
    if (
        owner
        and str(payload.get("scope") or "all") == "all"
        and payload.get("admin_only") is not True
        and set(payload.get("domain_ids") or []) <= readable
    ):
        return {"to": "metric_owner", "metric_id": metric_id, "owner_user_id": owner, "owner_name": names.get(owner)}
    return {"to": "admins", "metric_id": metric_id, "owner_user_id": None, "owner_name": None}


def _team_group(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, Mapping) or not raw.get("id") or not raw.get("name"):
        return None
    return {"id": str(raw["id"]), "name": group_labels.group_label(str(raw["name"]))}


def _kept_group(raw: Any) -> dict[str, str | None] | None:
    group = _team_group(raw)
    if group is None:
        return None
    return {**group, "reason": str(raw["reason"]) if raw.get("reason") else None}


def _reaches_everyone(shared_with: Mapping[str, Any]) -> bool:
    from src.db import SYSTEM_EVERYONE_GROUP

    if shared_with["kind"] == SHARED_WITH_EVERYONE:
        return True
    return shared_with["kind"] == SHARED_WITH_GROUPS and SYSTEM_EVERYONE_GROUP in shared_with["groups"]


def _team_hint_fields(row: Mapping[str, Any], scope: str, people: int, everyone: bool) -> dict[str, Any]:
    if not team_hint_scope_on():
        return {"team_hint_group": None, "team_hint_choices": [], "single_person_org_wide": False}
    payload = row.get("payload") or {}
    open_memory = row["status"] in OPEN_STATUSES and row["target_kind"] == TARGET_KIND_MEMORY
    group = _kept_group(payload.get(TEAM_HINT_GROUP_KEY))
    held = open_memory and scope == "all" and payload.get(SCOPE_HELD_KEY) is True
    choices = [g for g in map(_team_group, payload.get(TEAM_HINT_CHOICES_KEY) or []) if g] if held else []
    return {
        "team_hint_group": group if group and scope == f"group:{group['id']}" else None,
        "team_hint_choices": choices,
        "single_person_org_wide": open_memory and everyone and people == 1,
    }


def _suggested_user(row: Mapping[str, Any]) -> str | None:
    raw = (row.get("payload") or {}).get(SUGGESTED_SCOPE_KEY)
    if row.get("target_kind") != TARGET_KIND_MEMORY or not isinstance(raw, str):
        return None
    try:
        scope = Scope.parse(raw)
    except ValueError:
        return None
    return scope.user_id if scope.kind == KIND_USER else None


def _suggested_user_ids(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return [user_id for row in rows if (user_id := _suggested_user(row))]


def _suggested_scope(row: Mapping[str, Any], names: Mapping[str, str | None]) -> dict[str, Any] | None:
    user_id = _suggested_user(row)
    return None if user_id is None else {"scope": f"user:{user_id}", "name": names.get(user_id)}


def _checks_shown(row: Mapping[str, Any]) -> bool:
    from src.session_analysis.skill_checks import skill_apply_enabled

    return row["target_kind"] != TARGET_KIND_SKILL or skill_apply_enabled()


def _summary(
    row: dict[str, Any],
    evaluation: dict[str, Any] | None,
    sharing: DomainSharing,
    evidence: Mapping[str, Any] | None = None,
    names: Mapping[str, str | None] | None = None,
    owners: Mapping[str, str] | None = None,
    wait: Mapping[str, Any] | None = None,
    owner_reach: Mapping[str, frozenset[str]] | None = None,
    can_decide: bool = False,
    topic: Mapping[str, Any] | None = None,
    target_scope: str | None = None,
    curator_sets: Sequence[frozenset[str]] = (),
    item_titles: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    payload = row.get("payload") or {}
    scope = str(payload.get("scope") or payload.get("audience") or "all")
    domain_ids = list(payload.get("domain_ids") or [])
    gap = row["target_kind"] == TARGET_KIND_SOURCE_GAP
    shared_with = sharing.describe(scope, domain_ids).as_dict()
    return {
        "gap_kind": gap_kind(payload) if gap else None,
        "routed_to": _gap_route(payload, owners or {}, names or {}, owner_reach or {})
        if gap and row["status"] in OPEN_STATUSES
        else None,
        "id": row["id"],
        "target_kind": row["target_kind"],
        "action": row["action"],
        "target_id": row.get("target_id"),
        "status": row["status"],
        "subject": row["subject"],
        "title": str(payload.get("title") or row["subject"]),
        "statement": str(payload.get("statement") or ""),
        "scope": scope,
        "audience": scope,
        "audience_hint": payload.get("audience_hint"),
        **_team_hint_fields(row, scope, int((evidence or {}).get("people") or 0), _reaches_everyone(shared_with)),
        "suggested_scope": _suggested_scope(row, names or {}),
        "domain_ids": domain_ids,
        "conflict_item_ids": list(payload.get("conflict_item_ids") or []),
        "conflict_items": []
        if item_titles is None
        else [{"id": i, "title": item_titles.get(i)} for i in _conflict_ids(row)],
        "support_distinct_users": int(row.get("support_distinct_users") or 0),
        "evidence_count": int((evidence or {}).get("evidence_count") or 0),
        "evidence_withdrawn_at": _iso((evidence or {}).get("withdrawn_at")),
        "signal_kinds": dict((evidence or {}).get("signal_kinds") or {}),
        "evidence_people": int((evidence or {}).get("people") or 0),
        "evidence_conversations": int((evidence or {}).get("conversations") or 0),
        "evidence_added_by": _reviewer_names((evidence or {}).get("reviewer_ids") or [], names or {}),
        "shared_with": shared_with,
        "directive_findings": list(row.get("directive_findings") or []),
        "policy_decision": row.get("policy_decision"),
        "decided_by": row.get("decided_by"),
        "decided_by_name": (names or {}).get(row.get("decided_by") or ""),
        "decided_at": _iso(row.get("decided_at")),
        "decision_note": row.get("decision_note"),
        "created_at": _iso(row.get("created_at")),
        "semantic": _semantic(payload) if row["target_kind"] == SEMANTIC_TARGET_KIND else None,
        "evaluation": _evaluation(evaluation) if _checks_shown(row) else None,
        "check_wait": {**wait, "runs_at": _iso(wait["runs_at"])} if wait else None,
        "needs_person": _needs_person(payload),
        "failing_check": _failing_check(payload),
        "retargeted_from": payload.get("retargeted_from"),
        "promoted_from_source_gap": payload.get("promoted_from_source_gap") is True,
        "can_decide": can_decide,
        "topic": dict(topic) if topic else None,
        "can_merge": can_decide and _mergeable(row),
        "merged_into": payload.get(MERGED_INTO_KEY),
        "merged_from": [str(i) for i in payload.get(MERGED_FROM_KEY) or []],
        "target_scope": target_scope,
        "who_decides": who_decides(row, curator_sets),
        "cosigns": _cosigns(payload, names or {}),
        "skill": _skill(row) if row["target_kind"] == TARGET_KIND_SKILL else None,
        "passed_to_owners": _passed_to_owners(payload),
    }


def _passed_to_owners(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    from src.corporate_memory.question_routing import owners_on

    marker = payload.get(PASSED_TO_OWNERS_KEY)
    if not isinstance(marker, Mapping) or not owners_on():
        return None
    return {"by": str(marker.get("by") or ""), "at": marker.get("at"), "reason": str(marker.get("reason") or "")}


def _skill(row: dict[str, Any]) -> dict[str, Any]:
    payload = row.get("payload") or {}
    skill = payload.get("skill") or {}
    target = payload.get("target") or {}
    return {
        "name": str(skill.get("name") or row["subject"]),
        "description": str(skill.get("description") or ""),
        "body": str(skill.get("body") or ""),
        "target": {key: target.get(key) for key in SkillProposalTargetOut.model_fields}
        | {"kind": "update" if target.get("kind") == "update" else "new"},
        "finding_id": str(payload.get("finding_id") or ""),
        "node_id": str(payload.get("node_id") or ""),
        "topic_name": str(payload.get("topic_name") or ""),
        "routing_reason": str(payload.get("routing_reason") or ""),
        "overlap_checked": payload.get("overlap_checked") is not False,
        "applied": _skill_applied(payload.get("applied")),
    }


def _skill_applied(applied: Any) -> dict[str, Any] | None:
    if not isinstance(applied, dict):
        return None
    out = {key: applied.get(key) for key in SkillAppliedOut.model_fields if key in applied}
    out["groups"] = [str(g) for g in applied.get("groups") or []]
    out["groups_failed"] = [str(g) for g in applied.get("groups_failed") or []]
    if applied.get("destination") == "store" and applied.get("entity_id"):
        from src.repositories import store_submissions_repo

        latest = store_submissions_repo().latest_for_entity(str(applied["entity_id"]))
        out["store_review"] = str(latest.get("status")) if latest else None
    return out


def _cosigns(payload: Mapping[str, Any], names: Mapping[str, str | None]) -> list[dict[str, Any]]:
    entries = payload.get("cosigns") or {}
    named = {str(d) for d in payload.get("domain_ids") or []}
    current = statement_fingerprint(payload.get("statement"))
    return [
        {
            "domain_id": str(domain_id),
            "user_id": str(entry.get("user_id") or ""),
            "name": names.get(str(entry.get("user_id") or "")),
            "at": entry.get("at"),
        }
        for domain_id, entry in sorted(entries.items())
        if isinstance(entry, Mapping) and str(domain_id) in named and entry.get("statement") == current
    ]


def _cosigner_ids(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return [
        str(entry.get("user_id"))
        for row in rows
        for entry in ((row.get("payload") or {}).get("cosigns") or {}).values()
        if isinstance(entry, Mapping) and entry.get("user_id")
    ]


def _effects(rows: Sequence[dict[str, Any]], reviewer: _Reviewer) -> dict[str, dict[str, Any]]:
    return decision_effects(rows, sees=reviewer.sees, may_follow_move=reviewer.curated is None)


def _findings_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("session_analysis"))


def _skill_proposals_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("session_analysis_skill_proposals"))


def _proposal_topics(proposal_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    if not proposal_ids or not _findings_on():
        return {}
    return improvement_proposals_repo().evidence_topics(proposal_ids, reader=MemoryReader.organisation())


def _teaching_findings(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not _findings_on():
        return []
    from src.repositories import session_topic_findings_repo
    from src.repositories.improvement_proposals_pg import NOT_SUPPORT_KINDS
    from src.session_analysis.topic_findings import REPEATED_TEACHING

    threads = sorted(
        {
            (str(e["source"]), str(e["thread_id"]))
            for e in rows
            if e.get("source")
            and e.get("thread_id")
            and not e.get("withdrawn_at")
            and e.get("evidence_kind") not in NOT_SUPPORT_KINDS
        }
    )
    return [
        {
            "finding_id": f["id"],
            "node_id": f["node_id"],
            "level": f["level"],
            "node_name": f["node_name"],
            "detected_at": _iso(f["detected_at"]),
            "conversations": int(f["conversations"]),
        }
        for f in session_topic_findings_repo().for_threads(threads, REPEATED_TEACHING)
    ]


def _mergeable(row: dict[str, Any]) -> bool:
    return (
        row["target_kind"] == TARGET_KIND_MEMORY
        and not is_conflict(row)
        and bool((row.get("payload") or {}).get("domain_ids"))
        and (row.get("payload") or {}).get("admin_only") is not True
        and row["action"] in MERGEABLE_ACTIONS
        and row["status"] in OPEN_STATUSES
        and row["status"] != STATUS_EVALUATING
    )


def _visible_evidence(counts: Mapping[str, Any] | None, *, withheld: bool) -> dict[str, Any]:
    visible = dict(counts or {})
    return {**visible, "reviewer_ids": []} if withheld else visible


def _reviewer_names(reviewer_ids: Sequence[str], names: Mapping[str, str | None]) -> list[str]:
    return [name for name in (names.get(user_id) for user_id in reviewer_ids) if name]


def _semantic(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "model_id": str(payload.get("model_id") or ""),
        "address": str(payload.get("address") or ""),
        "op": str(payload.get("op") or ""),
        "base_text": str(payload.get("base_text") or ""),
        "current_text": str(payload.get("current_text") or ""),
        "new_text": str(payload.get("new_text") or ""),
        "probe_verdict": str(payload.get("probe_verdict") or ""),
        "probe_reason": payload.get("probe_reason"),
        "supersedes_memory_item_ids": [str(i) for i in payload.get("supersedes_memory_item_ids") or []],
    }


def _fields(model: type[BaseModel], row: dict[str, Any], timestamp: str) -> dict[str, Any]:
    return {**{k: row.get(k) for k in model.model_fields}, timestamp: _iso(row.get(timestamp))}


def _worse_check(comparison: CheckComparison, reviewer: _Reviewer) -> MemoryWorseCheckOut:
    reader = MemoryReader.organisation()
    check = memory_checks_repo().get_check(comparison.check_id, reader=reader) or {}
    item_id = check.get("item_id") if comparison.role == ROLE_REGRESSION else None
    item = memory_items_repo().get(item_id, reader=reader) if item_id else None
    shown = item if item is not None and reviewer.sees(item.get("domain_ids") or []) else None
    hidden = comparison.role == ROLE_REGRESSION and shown is None
    return MemoryWorseCheckOut(
        check_id=comparison.check_id,
        title=None if hidden else str(check.get("title") or check.get("question") or ""),
        role=comparison.role,
        item_id=shown["id"] if shown else None,
        item_title=(shown.get("title") or None) if shown else None,
        candidate_passes=comparison.with_item.passes,
        candidate_attempts=comparison.with_item.attempts,
        baseline_passes=comparison.without_item.passes,
        baseline_attempts=comparison.without_item.attempts,
    )


def _verification(row: dict[str, Any] | None, reviewer: _Reviewer) -> MemoryVerificationOut | None:
    if row is None:
        return None
    tally, fair = _check_tally(row)
    fields = {
        **_fields(MemoryVerificationOut, row, "started_at"),
        "reason": _evaluation_reason(row),
        "finished_at": _iso(row.get("finished_at")),
        "candidate_passes": tally.with_item.passes if tally.with_item else None,
        "candidate_attempts": tally.with_item.attempts if tally.with_item else None,
        "baseline_passes": tally.without_item.passes if tally.without_item else None,
        "baseline_attempts": tally.without_item.attempts if tally.without_item else None,
        "worse_checks": [_worse_check(c, reviewer) for c in tally.worse],
        "neighbour_margin": float(row["margin"]) if fair else None,
        "unstable_checks": [_worse_check(c, reviewer) for c in tally.skipped] if fair else [],
        "neighbour_hold": _hold_state(row) if fair and tally.skipped else None,
        "stopped_early": tally.stopped_early,
    }
    return MemoryVerificationOut.model_validate({**fields, "evaluation_id": row["id"]})


def _agent_name(agent_id: str | None) -> str | None:
    if not agent_id:
        return None
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    return str(agent.get("name") or agent_id) if agent else None


def _user_names(user_ids: Collection[str | None]) -> dict[str, str | None]:
    ids = sorted({str(i) for i in user_ids if i and i != AUTOPILOT_ACTOR})
    named: dict[str, str | None] = {AUTOPILOT_ACTOR: AUTOPILOT_NAME} if AUTOPILOT_ACTOR in user_ids else {}
    if not ids:
        return named
    return {
        **named,
        **{
            user_id: (info.get("name") or "").strip() or info.get("email") or None
            for user_id, info in users_repo().get_info_by_ids(ids).items()
        },
    }


def chat_access(chat_id: str) -> ChatAccess | None:
    session = chat_session_repo().get_session(chat_id)
    if session is None:
        return None
    owner = users_repo().get_by_email(session.user_email)
    return ChatAccess(
        owner_email=session.user_email,
        owner_id=str(owner["id"]) if owner else None,
        transcript_available=chat_transcript_exportable(session, owner),
    )


def _evidence_list(
    rows: Sequence[dict[str, Any]], names: Mapping[str, str | None], reviewer: _Reviewer
) -> list[MemoryEvidenceOut]:
    chats = chats_by_id(chat_thread_ids(rows), chat_access)
    return [_evidence(row, names, reviewer, chats) for row in rows]


def _evidence(
    row: dict[str, Any], names: Mapping[str, str | None], reviewer: _Reviewer, chats: Mapping[str, ChatAccess]
) -> MemoryEvidenceOut:
    return MemoryEvidenceOut.model_validate(
        {
            **_fields(MemoryEvidenceOut, row, "conversation_end"),
            "withdrawn_at": _iso(row.get("withdrawn_at")),
            "agent_name": _agent_name(row.get("agent_id")),
            "user_name": names.get(row.get("user_id") or ""),
            "conversation_url": _conversation_url(row, reviewer, chats),
        }
    )


def _conversation_url(row: dict[str, Any], reviewer: _Reviewer, chats: Mapping[str, ChatAccess]) -> str | None:
    return conversation_url(
        row,
        viewer_email=str(reviewer.user.get("email") or ""),
        viewer_reads_transcripts=reviewer.curated is None and can_read_transcripts(reviewer.id),
        chats=chats,
    )


def _needs_person(payload: Mapping[str, Any]) -> str | None:
    from src.corporate_memory.check_recovery import NEEDS_PERSON_REASONS
    from src.repositories.improvement_proposals_pg import NEEDS_PERSON_KEY

    reason = payload.get(NEEDS_PERSON_KEY)
    return reason if reason in NEEDS_PERSON_REASONS else None


def _failing_check(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    from src.corporate_memory.check_recovery import failing_check

    return failing_check(payload) if _needs_person(payload) else None


def _check_waits(proposal_ids: Sequence[str]) -> dict[str, dict]:
    config = get_memory_config()
    if config is None or not proposal_ids:
        return {}
    try:
        return check_waits(proposal_ids, config, datetime.now(UTC))
    except Exception:
        logger.warning("memory review: reading the memory check queue failed", exc_info=True)
        return {}


def _original_statement(row: dict[str, Any], reviewer: _Reviewer) -> dict[str, Any]:
    original = (row.get("payload") or {}).get("original_statement")
    return {"original_statement": original} if original and reviewer.curated is None else {}


def _proposal(
    row: dict[str, Any], reviewer: _Reviewer, *, withhold_evidence: bool = False, can_decide: bool = False
) -> MemoryProposalOut:
    hidden = bool(_hidden_ids([row], reviewer))
    latest = memory_checks_repo().latest_evaluation(row["id"], reader=MemoryReader.organisation())
    wait = _check_waits([row["id"]]).get(row["id"])
    evidence = _with_withdrawal(
        {
            row["id"]: _visible_evidence(
                improvement_proposals_repo()
                .evidence_summary([row["id"]], reader=MemoryReader.organisation())
                .get(row["id"]),
                withheld=withhold_evidence,
            )
        },
        [row["id"]],
    )[row["id"]]
    rows = row.get("evidence") or []
    owners = _gap_owners([row])
    owner_reach = _gap_reach([row])
    target_scope = _target_scopes([row], reviewer).get(row.get("target_id") or "")
    curator_sets = _curator_sets([row])
    effects = _effects([row], reviewer).get(row["id"])
    item_titles = _conflict_titles([row], reviewer)
    if withhold_evidence:
        summary = _summary(
            row,
            latest,
            DomainSharing.load(),
            evidence,
            _user_names([row.get("decided_by"), *owners.values(), *_cosigner_ids([row]), *_suggested_user_ids([row])]),
            owners,
            wait,
            owner_reach=owner_reach,
            can_decide=can_decide,
            target_scope=target_scope,
            curator_sets=curator_sets,
            item_titles=item_titles,
        )
        if summary["semantic"] is not None:
            summary["semantic"]["probe_reason"] = None
        return MemoryProposalOut.model_validate(
            _concealed(
                {
                    **summary,
                    "effects": effects,
                    "evidence": [],
                    "evidence_withheld": True,
                    "evidence_summary": _evidence_summary(rows, evidence),
                    "verification": _verification(latest, reviewer),
                    "held_for_people": _held_for_people(row, reviewer),
                    "conflict_request": _conflict_request(row, reviewer),
                },
                hidden,
            )
        )
    names = _user_names(
        [
            *(e.get("user_id") for e in rows),
            row.get("decided_by"),
            *owners.values(),
            *_cosigner_ids([row]),
            *_suggested_user_ids([row]),
        ]
    )
    topic = _proposal_topics([row["id"]]).get(row["id"])
    return MemoryProposalOut.model_validate(
        _concealed(
            {
                **_summary(
                    row,
                    latest,
                    DomainSharing.load(),
                    evidence,
                    names,
                    owners,
                    wait,
                    owner_reach=owner_reach,
                    can_decide=can_decide,
                    target_scope=target_scope,
                    curator_sets=curator_sets,
                    topic=topic,
                    item_titles=item_titles,
                ),
                **_original_statement(row, reviewer),
                "effects": effects,
                "evidence": _evidence_list(rows, names, reviewer),
                "verification": _verification(latest, reviewer),
                "topic_findings": _teaching_findings(rows),
                "held_for_people": _held_for_people(row, reviewer),
                "conflict_request": _conflict_request(row, reviewer),
            },
            hidden,
        )
    )


def _sees_definitions(reviewer: _Reviewer) -> bool:
    from src.rbac import _credential_surface

    return reviewer.curated is None and _credential_surface(reviewer.user) == "all"


def _held_for_people(row: dict[str, Any], reviewer: _Reviewer) -> dict[str, Any] | None:
    from src.corporate_memory.autopilot import autopilot_on, held_explained

    if row["target_kind"] != TARGET_KIND_MEMORY or row["status"] not in OPEN_STATUSES or not autopilot_on():
        return None
    try:
        return held_explained(row, show_definitions=_sees_definitions(reviewer))
    except Exception:
        logger.warning("memory review: could not say why %s waits for a person", row["id"], exc_info=True)
        return None


def _conflict_request(row: dict[str, Any], reviewer: _Reviewer) -> ProposalConflictRequestOut | None:
    from src.company_decisions.requests import can_see, caller_for

    if not is_conflict(row):
        return None
    try:
        found = decision_requests_repo().memory_conflict_for(row["id"])
    except RequiresPostgresBackend:
        return None
    if found is None or not can_see(caller_for(reviewer.user, person_credential=True, via="web"), found):
        return None
    return ProposalConflictRequestOut(id=found["id"], status=found["status"])


def _evidence_summary(rows: Sequence[dict[str, Any]], counts: Mapping[str, Any]) -> MemoryEvidenceSummaryOut:
    live = [e for e in rows if not e.get("withdrawn_at") and e.get("evidence_kind") != EVIDENCE_KIND_WITHDRAWAL]
    moments = sorted(m for m in (e.get("conversation_end") or e.get("created_at") for e in live) if m is not None)
    return MemoryEvidenceSummaryOut(
        conversations=int(counts.get("conversations") or 0),
        people=int(counts.get("people") or 0),
        first_at=_iso(moments[0]) if moments else None,
        last_at=_iso(moments[-1]) if moments else None,
        signal_kinds=dict(counts.get("signal_kinds") or {}),
    )


def _check(row: dict[str, Any]) -> MemoryCheckOut:
    expected, forbidden = expectation_text(row.get("expectations") or {})
    fields = {
        **_fields(MemoryCheckOut, row, "created_at"),
        "expected_answer": expected,
        "must_not_say": forbidden,
        "may_give_away_answer": gives_answer_away(
            str(row.get("question") or ""), (row.get("expectations") or {}).get("must_state")
        ),
    }
    return MemoryCheckOut.model_validate(fields)


def _check_run(row: dict[str, Any]) -> MemoryCheckRunOut:
    summary: ArmSummary = row["summary"]
    fields = {
        **_fields(MemoryCheckRunOut, row, "created_at"),
        "passes": summary.passes,
        "attempts": summary.attempts,
        "label": arm_label(row["role"], row["arm"]),
        "outcome": outcome_text(summary),
        "problems": summary.problems,
    }
    return MemoryCheckRunOut.model_validate(fields)


def _latest_check_run(
    runs: list[dict[str, Any]], reader: MemoryReader, proposal_id: str | None
) -> MemoryCheckLatestOut | None:
    repo = memory_checks_repo()
    current = repo.latest_evaluation(proposal_id, reader=reader) if proposal_id else None
    latest = latest_arms(runs)
    if latest is None:
        stopped = unfinished_verdict(current, answers=ANSWERS_NONE) if current else None
        if current is None or stopped is None:
            return None
        return MemoryCheckLatestOut(evaluation_id=current["id"], verdict=stopped, answers=[])
    evaluation_id, role, with_item, without_item = latest
    evaluation = repo.get_evaluation(evaluation_id, reader=reader) or {}
    if role != ROLE_PROPOSAL:
        current = None
    partial = unfinished_verdict(evaluation, answers=ANSWERS_PARTIAL)
    outcome = partial_outcome_text if partial else outcome_text
    answers = [
        MemoryCheckAnswerOut(
            label=arm_label(role, s.arm), outcome=outcome(s), answer=s.answer, answer_right=s.answer_right
        )
        for s in (with_item, without_item)
        if s is not None
    ]
    shown = ANSWERS_PARTIAL if current is not None and current["id"] == evaluation_id else ANSWERS_EARLIER
    verdict = (
        (unfinished_verdict(current, answers=shown) if current else None)
        or partial
        or verdict_text(role, with_item, without_item, margin=float(evaluation.get("margin") or 0.0))
    )
    return MemoryCheckLatestOut(evaluation_id=evaluation_id, verdict=verdict, answers=answers)


def _sees_check(reviewer: _Reviewer, row: dict[str, Any]) -> bool:
    if reviewer.curated is None:
        return True
    if not row.get("proposal_id") and not row.get("item_id"):
        return False
    if row.get("proposal_id"):
        proposal = improvement_proposals_repo().get(row["proposal_id"], reader=MemoryReader.organisation())
        if proposal is None or not reviewer.sees_proposal(proposal):
            return False
    if row.get("item_id"):
        item = memory_items_repo().get(row["item_id"], reader=MemoryReader.organisation())
        if item is None or not reviewer.sees(item["domain_ids"]):
            return False
    return True


def _hidden_check_proposals(rows: Sequence[dict[str, Any]], reviewer: _Reviewer) -> set[str]:
    proposals = improvement_proposals_repo()
    ids = sorted({str(r["proposal_id"]) for r in rows if r.get("proposal_id")})
    found = [p for i in ids if (p := proposals.get(i, reader=MemoryReader.organisation())) is not None]
    return _hidden_ids(found, reviewer)


def _item(row: dict[str, Any], hidden: Collection[str], sharing: DomainSharing) -> MemoryItemOut:
    scope = str(row.get("scope") or "all")
    shared = sharing.describe(scope, row.get("domain_ids") or []).as_dict()
    out = MemoryItemOut.model_validate(
        {
            **_fields(MemoryItemOut, row, "updated_at"),
            "scope": scope,
            "audience": scope,
            "shared_with": shared,
            "disputed": bool(row.get("disputed")),
            "retired_at": _iso(row.get("retired_at")),
        }
    )
    return out.model_copy(update={"proposal_id": None}) if out.proposal_id in hidden else out


def _retirement(
    row: dict[str, Any], reviewer: _Reviewer, names: Mapping[str, str | None]
) -> MemoryRetirementOut | None:
    if row.get("status") == "active":
        return None
    return MemoryRetirementOut(
        retired_by_name=names.get(row.get("retired_by") or ""),
        note=row.get("retired_note"),
        proposal_id=_openable_proposal(row.get("retired_by_proposal_id"), reviewer),
    )


def _openable_proposal(proposal_id: str | None, reviewer: _Reviewer) -> str | None:
    if not proposal_id or proposal_id in _hidden_proposals(reviewer, [proposal_id]):
        return None
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    return proposal_id if proposal is not None and reviewer.sees_proposal(proposal) else None


def _failing_proposal_id(item_id: str, visible: Sequence[MemoryItemOpenProposalOut]) -> str | None:
    from src.corporate_memory.check_recovery import NEEDS_RECHECK
    from src.repositories.improvement_proposals_pg import NEEDS_PERSON_KEY

    rows = improvement_proposals_repo().open_with_payload_value(
        target_kind="memory", key=NEEDS_PERSON_KEY, value=NEEDS_RECHECK, reader=MemoryReader.organisation()
    )
    shown = {proposal.id for proposal in visible}
    return next((row["id"] for row in rows if row.get("target_id") == item_id and row["id"] in shown), None)


def _open_proposals(item_id: str, reviewer: _Reviewer) -> list[MemoryItemOpenProposalOut]:
    rows = improvement_proposals_repo().open_for_item(item_id, reader=MemoryReader.organisation())
    return [
        MemoryItemOpenProposalOut(
            id=row["id"],
            action=row["action"],
            title=str((row.get("payload") or {}).get("title") or row["subject"]),
            statement=str((row.get("payload") or {}).get("statement") or ""),
            role="target" if row.get("target_id") == item_id else "conflict",
            closes_on_retire=settled_by_retiring(row, item_id, reviewer.curated),
        )
        for row in rows
        if reviewer.sees_proposal(row)
    ]


def _hidden_proposals(reviewer: _Reviewer, proposal_ids: Sequence[str | None]) -> set[str]:
    held = hidden_proposal_ids(proposal_ids, reviewer.id)
    if reviewer.curated is None:
        return held
    return held | improvement_proposals_repo().admin_only_ids(
        [pid for pid in proposal_ids if pid], reader=MemoryReader.organisation()
    )


def _revision(row: dict[str, Any], hidden: Collection[str], names: Mapping[str, str | None]) -> MemoryRevisionOut:
    scope = str(row.get("scope") or "all")
    out = MemoryRevisionOut.model_validate(
        {
            **_fields(MemoryRevisionOut, row, "created_at"),
            "scope": scope,
            "audience": scope,
            "created_by_name": names.get(row.get("created_by") or ""),
        }
    )
    return out.model_copy(update={"proposal_id": None}) if out.proposal_id in hidden else out


def _conflict_ids(row: Mapping[str, Any]) -> list[str]:
    if row.get("action") != RESOLVE_CONFLICT:
        return []
    named = [row.get("target_id"), *((row.get("payload") or {}).get("conflict_item_ids") or [])]
    return list(dict.fromkeys(str(i) for i in named if i))


def _conflict_titles(rows: Sequence[dict[str, Any]], reviewer: _Reviewer) -> dict[str, str]:
    wanted = [i for r in rows for i in _conflict_ids(r)]
    items = memory_items_repo()
    titles = items.current_titles(wanted, reader=MemoryReader.organisation())
    if reviewer.curated is None or not titles:
        return titles
    with items.transaction() as conn:
        domains = items.domain_ids_for(list(titles), conn=conn, reader=MemoryReader.organisation())
    return {i: title for i, title in titles.items() if reviewer.sees(domains.get(i, []))}


def _target_scopes(rows: Sequence[dict[str, Any]], reviewer: _Reviewer) -> dict[str, str]:
    targets = [str(r["target_id"]) for r in rows if r.get("target_id") and r.get("action") in SCOPE_KEEPING_ACTIONS]
    items = memory_items_repo()
    scopes = items.current_scopes(targets, reader=MemoryReader.organisation())
    if reviewer.curated is None or not scopes:
        return scopes
    with items.transaction() as conn:
        domains = items.domain_ids_for(list(scopes), conn=conn, reader=MemoryReader.organisation())
    return {i: scope for i, scope in scopes.items() if reviewer.sees(domains.get(i, []))}


def _review_error(exc: ReviewError) -> HTTPException:
    detail = {"error": exc.code, "message": exc.message} if exc.message else {"error": exc.code}
    return HTTPException(status_code=exc.status, detail=detail)


HIDDEN_TITLE = "Hidden: found answering as a person you may not view as"
HIDDEN_STATEMENT = "You may not view as the person Brain Score found this for, so its wording is hidden."
_CONCEALED: dict[str, Any] = {
    "subject": HIDDEN_TITLE,
    "title": HIDDEN_TITLE,
    "statement": HIDDEN_STATEMENT,
    "original_statement": None,
    "directive_findings": [],
    "decision_note": None,
    "topic": None,
    "cosigns": [],
    "can_decide": False,
    "can_merge": False,
    "effects": None,
    "evidence": [],
    "evidence_summary": None,
    "verification": None,
    "held_for_people": None,
    "topic_findings": [],
    "conflict_request": None,
    "content_hidden": True,
}


def _concealed(out: dict[str, Any], hidden: bool) -> dict[str, Any]:
    return {**out, **_CONCEALED} if hidden else out


def _hidden_ids(rows: Sequence[dict[str, Any]], reviewer: _Reviewer) -> set[str]:
    return hidden_among(rows, reviewer.id)


def _blind_scopes(reviewer: _Reviewer) -> list[str]:
    scopes = improvement_proposals_repo().suggested_scopes(reader=MemoryReader.organisation())
    return [s for s in scopes if persona_hidden({"payload": {SUGGESTED_SCOPE_KEY: s}}, reviewer.id)]


def _content_hidden() -> HTTPException:
    return HTTPException(status_code=403, detail={"error": CONTENT_HIDDEN, "message": CONTENT_HIDDEN_MESSAGE})


def _proposal_or_404(proposal_id: str) -> dict[str, Any]:
    row = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if row is None or (row["target_kind"] == TARGET_KIND_SKILL and not _skill_proposals_on()):
        raise HTTPException(status_code=404, detail={"error": "proposal_not_found"})
    return row


def _item_or_404(item_id: str) -> dict[str, Any]:
    row = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "item_not_found"})
    return row


def _encode_item_cursor(row: dict[str, Any]) -> str:
    return f"{row['updated_at'].isoformat()}|{row['id']}"


def _encode_cursor(row: dict[str, Any]) -> str:
    return f"{row['created_at'].isoformat()}|{row['id']}"


def _decode_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    stamp, _, row_id = cursor.partition("|")
    try:
        return datetime.fromisoformat(stamp), row_id
    except ValueError:
        raise HTTPException(status_code=422, detail={"error": "invalid_cursor"}) from None


def _after(row: dict[str, Any], marker: tuple[datetime, str] | None) -> bool:
    if marker is None:
        return True
    created, last_id = marker
    return row["created_at"] < created or (row["created_at"] == created and row["id"] > last_id)


def _in_status(row_status: str, status: str | None) -> bool:
    if status is None:
        return True
    return row_status in OPEN_STATUSES if status == "open" else row_status == status


def _requested_facets(action: list[str] | None, domain_id: list[str] | None, check: list[str] | None) -> ProposalFacets:
    return ProposalFacets(
        actions=tuple(action or ()), domain_ids=tuple(domain_id or ()), check_kinds=tuple(check or ())
    )


@dataclass(frozen=True)
class _ProposalPage:
    rows: list[dict[str, Any]]
    status_counts: dict[str, int]
    total: int
    facet_counts: ProposalFacetCounts
    next_cursor: str | None


def _status_total(counts: dict[str, int], status: str | None) -> int:
    return sum(n for name, n in counts.items() if _in_status(name, status))


def _tally(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _owner_page(
    reviewer: _Reviewer, scope: dict[str, Any], status: str | None, limit: int, cursor: str | None
) -> _ProposalPage:
    models: dict[str, Any] = {}
    rows = improvement_proposals_repo().list(limit=None, **scope)
    visible = [r for r in rows if reviewer.owner_sees(r, models)]
    counts = _tally([row["status"] for row in visible])
    in_status = [r for r in visible if _in_status(r["status"], status)]
    marker = _decode_cursor(cursor)
    wanted = [r for r in in_status if _after(r, marker)]
    page = wanted[:limit]
    counted = in_status
    facets = ProposalFacetCounts(
        action=_tally([r["action"] for r in counted]),
        domain={"none": len(counted)} if counted else {},
        check={"not_checked": len(counted)} if counted else {},
    )
    next_cursor = _encode_cursor(page[-1]) if len(wanted) > limit else None
    return _ProposalPage(page, counts, len(in_status), facets, next_cursor)


def _proposal_page(
    reviewer: _Reviewer,
    owner_list: bool,
    scope: dict[str, Any],
    status: str | None,
    limit: int,
    cursor: str | None,
) -> _ProposalPage:
    if owner_list:
        return _owner_page(reviewer, scope, status, limit, cursor)
    repo = improvement_proposals_repo()
    rows = repo.list(status=status, limit=limit + 1, after=_decode_cursor(cursor), **scope)
    page = rows[:limit]
    counts = repo.count_by_status(**scope)
    facet_scope = {key: value for key, value in scope.items() if key != "action"}
    facets = repo.facet_counts(status=status, **facet_scope)
    return _ProposalPage(
        page,
        counts,
        _status_total(counts, status),
        facets,
        _encode_cursor(page[-1]) if len(rows) > limit else None,
    )


@router.get("/proposals", response_model=MemoryProposalListResponse)
def list_memory_proposals(
    status: ProposalStatusFilter | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=300),
    q: str | None = Query(None, max_length=200),
    reviewer: _Reviewer = Depends(proposal_reviewer),
    target_kind: TargetKind = Query("memory"),
    action: list[ProposalAction] | None = Query(None),
    domain_id: list[str] | None = Query(None, max_length=100),
    check: list[ProposalCheck] | None = Query(None),
) -> MemoryProposalListResponse:
    """Proposals waiting for or past review, newest first, each with its latest check evaluation.

    Admins see all; a domain curator sees memory proposals in their domains, except one an admin moved over from
    the semantic layer, whose evidence stays admin-only. `target_kind=semantic_model` lists semantic-layer findings
    instead, and `target_kind=source_gap` lists the source gaps found in conversations, which never enter Review;
    both are admin-only, except that a metric owner sees the organisation-wide semantic-layer findings on the metrics
    they own. `target_kind=skill` lists the skills drafted from low-success Topic Findings, admin-only, and answers
    `404 skill_proposals_disabled` while the `session_analysis_skill_proposals` switch is off. `action`
    narrows the list to proposal actions, e.g. `resolve_conflict`, `domain_id` to proposals in
    any of the given domains (`none`: proposals with no domain) and `check` to check states (`queued`, `checking`,
    `verified`, `no_gain`, `failed`, `could_not_check`, `decided_without`, `not_checked`); each may repeat and
    keeps the proposals matching any of its values. `status=open` lists every
    proposal still waiting for review (queued, checking, or checked), however many were decided since. `cursor` (the
    `next_cursor` of the previous page) pages through the list newest first, `q` narrows it to proposals whose
    title, statement or subject contains the text, and `status_counts` gives the true total per status for the
    same filters. `total` counts every match, and `action_counts`, `domain_counts` and `check_counts` count the
    proposals each value of that filter would show with the other filters kept. Each row's
    `can_decide` says whether the signed-in reviewer may reject it.
    """
    owner_list = target_kind == SEMANTIC_TARGET_KIND and reviewer.curated is not None and bool(reviewer.owned)
    if target_kind != "memory" and reviewer.curated is not None and not owner_list:
        raise _forbidden()
    passed_list = target_kind == "memory" and reviewer.curated is not None and not reviewer.curated
    if target_kind == TARGET_KIND_SKILL and not _skill_proposals_on():
        raise HTTPException(status_code=404, detail={"error": "skill_proposals_disabled"})
    scope = {
        "target_kind": target_kind,
        "domain_ids": None if reviewer.curated is None or owner_list else sorted(reviewer.curated),
        "include_unassigned": reviewer.curated is None,
        "action": None,
        "include_admin_only": reviewer.curated is None,
        "metric_ids": sorted(reviewer.owned) if owner_list else None,
        "reader": MemoryReader.organisation(),
        "query": q.strip() if q and q.strip() else None,
        "facets": _requested_facets(action, domain_id, check),
        "passed_within": sorted(reviewer.decided) if passed_list else None,
        "query_blind": _blind_scopes(reviewer) if q and q.strip() else [],
    }
    if passed_list:
        scope["domain_ids"] = None
    listed = _proposal_page(reviewer, owner_list, scope, status, limit, cursor)
    rows, status_counts, next_cursor = listed.rows, listed.status_counts, listed.next_cursor
    ids = [r["id"] for r in rows]
    evaluations = memory_checks_repo().latest_evaluations(ids, reader=MemoryReader.organisation())
    evidence = improvement_proposals_repo().evidence_summary(ids, reader=MemoryReader.organisation())
    sharing = DomainSharing.load()
    owners = _gap_owners(rows)
    owner_reach = _gap_reach(rows)
    evidence = _with_withdrawal(
        {r["id"]: _visible_evidence(evidence.get(r["id"]), withheld=reviewer.owns_only(r)) for r in rows}, ids
    )
    reviewers = [user_id for counts in evidence.values() for user_id in counts.get("reviewer_ids") or []]
    names = _user_names(
        [
            *(r.get("decided_by") for r in rows),
            *owners.values(),
            *reviewers,
            *_cosigner_ids(rows),
            *_suggested_user_ids(rows),
        ]
    )
    waits = _check_waits(ids) if target_kind == "memory" else {}
    topics = {} if owner_list else _proposal_topics(ids)
    target_scopes = _target_scopes(rows, reviewer)
    curator_sets = _curator_sets(rows)
    effects = _effects(rows, reviewer)
    item_titles = _conflict_titles(rows, reviewer)
    hidden = _hidden_ids(rows, reviewer)
    return MemoryProposalListResponse(
        status_counts=status_counts,
        total=listed.total,
        action_counts=listed.facet_counts.action,
        domain_counts=listed.facet_counts.domain,
        check_counts=listed.facet_counts.check,
        next_cursor=next_cursor,
        proposals=[
            MemoryProposalSummaryOut.model_validate(
                _concealed(
                    {
                        **_summary(
                            r,
                            evaluations.get(r["id"]),
                            sharing,
                            evidence.get(r["id"]),
                            names,
                            owners,
                            waits.get(r["id"]),
                            owner_reach=owner_reach,
                            can_decide=reviewer.may_decide(r),
                            topic=topics.get(r["id"]),
                            target_scope=target_scopes.get(r.get("target_id") or ""),
                            curator_sets=curator_sets,
                            item_titles=item_titles,
                        ),
                        "effects": effects.get(r["id"]),
                    },
                    r["id"] in hidden,
                )
            )
            for r in rows
        ],
    )


@router.get("/proposals/{proposal_id}", response_model=MemoryProposalOut)
def get_memory_proposal(proposal_id: str, reviewer: _Reviewer = Depends(proposal_reviewer)) -> MemoryProposalOut:
    """One memory proposal with its evidence. Admins, or a curator of one of its domains.

    The owner of the metric an organisation-wide semantic-layer finding is about may open it too; they get an
    evidence summary in place of the evidence, which quotes other people's conversations.
    """
    row = _proposal_or_404(proposal_id)
    if not reviewer.sees_proposal(row):
        raise _forbidden()
    return _proposal(
        row, reviewer, withhold_evidence=reviewer.withholds_proposal_quotes(row), can_decide=reviewer.may_decide(row)
    )


@router.patch("/proposals/{proposal_id}", response_model=MemoryDecisionOut)
@refreshes_admin_queue
def decide_memory_proposal(
    proposal_id: str,
    body: MemoryProposalDecisionIn,
    request: Request,
    background_tasks: BackgroundTasks,
    reviewer: _Reviewer = Depends(proposal_reviewer),
) -> MemoryDecisionOut:
    """Approve (optionally with edits) or reject a memory proposal. Approval applies it to the item store.

    A curator rejects only a proposal whose domains are all domains they curate. A curator approves only when they
    also curate every domain the approval touches: the domains after any edit, and the current domains of the
    item it updates or retires and of every item a conflict resolution retires. A reject ignores edits.

    A semantic-layer finding (`target_kind=semantic_model`) is decided by an admin, or by the owner of the metric
    it is about when it is organisation-wide: approving it writes a semantic annotation, returned as `annotation`,
    and `new_text` is the one field an approval may edit.

    `expected_statement` and `expected_title`, when sent with an approval of a memory proposal, are the wording the
    approver was looking at; if someone edited the statement meanwhile the answer is `409 statement_changed` and
    nothing is applied. A proposal with a `suggested_scope` approved without `scope` applies at that suggested
    scope. An update or conflict resolution whose current item was retired answers
    `409 target_not_active` unless `as_new_item` is sent, which adds its statement as a new item instead; a retire
    proposal whose item is already retired closes as applied without changing it.

    A skill proposal (`target_kind=skill`) is decided by an admin. Approving one applies it: a new skill is
    published to the Store as an organisation skill (listed for everyone once the Store's review approves it) and
    installed for `groups`, an update to a Store skill becomes
    a pending Store version, and an update to a curated-marketplace skill is recorded for its maintainers to apply;
    the proposal's `skill.applied` says which. Approval answers `409 skill_apply_unavailable` while skill checks
    and apply are off, `409 skill_checks_running` while its checks run, `409 skill_not_checked` before
    any check run, `409 skill_check_incomplete` when its last check run did not finish (the daily budget ran out or a
    run failed), `409 skill_check_failed` when a check got
    worse with the skill, `409 skill_store_blocked` when the Store's safety review refuses it, `409
    skill_target_pending` while the Store skill it updates has a version under review, and `422
    skill_groups_required` for a new skill without `groups`. Every decision on a skill proposal answers `404
    proposal_not_found` while the `session_analysis_skill_proposals` switch is off.

    A source gap (`target_kind=source_gap`) is decided by an admin: `reject` dismisses it, and while curator
    routing (`memory_curator_routing`) is on, `approve` resolves a gap that needs a fix at the source
    (`gap_kind=fix`); any other approval of a gap answers `409 source_gap_needs_promotion`.
    """
    row = _proposal_or_404(proposal_id)
    if body.decision == "approve" and row.get("target_kind") == TARGET_KIND_SKILL:
        return _approve_skill(proposal_id, body, reviewer, request, background_tasks)
    if body.groups:
        raise HTTPException(status_code=422, detail={"error": "groups_not_applicable"})
    guard = {"expected_statement", "expected_title", "as_new_item", "groups"}
    edits = (
        body.model_dump(exclude={"decision", "note", *guard}, exclude_none=True) if body.decision == "approve" else {}
    )
    as_decision_owner = reviewer.decides_as_owner(row)
    try:
        result = decide(
            proposal_id,
            decision=body.decision,
            actor_id=reviewer.id,
            note=body.note,
            edits=edits,
            curated=reviewer.deciding_scope(row),
            owned_metric_ids=reviewer.owned,
            owner_domain_ids=reviewer.owned_domains,
            expected_statement=body.expected_statement,
            expected_title=body.expected_title,
            as_new_item=body.as_new_item is True,
        )
    except ReviewError as exc:
        if exc.code == "volatile_count":
            raise _volatile_count_error(proposal_id, body.new_text) from exc
        raise _review_error(exc) from exc
    item = result["item"]
    annotation = result.get("annotation")
    response = MemoryDecisionOut(
        proposal=_proposal(
            result["proposal"],
            reviewer,
            withhold_evidence=result.get("decided_as") == "metric_owner"
            or reviewer.withholds_proposal_quotes(result["proposal"]),
        ),
        item=_item(mark_disputed([item])[0], frozenset(), DomainSharing.load()) if item else None,
        annotation=SemanticAnnotationAdminOut.model_validate(annotation) if annotation else None,
    )
    if result["proposal"]["target_kind"] == SEMANTIC_TARGET_KIND:
        if body.decision == "reject":
            log_safe(
                user_id=reviewer.id,
                action="semantic_finding.reject",
                resource=f"improvement_proposal:{proposal_id}",
                params={"note": body.note, "as": result.get("decided_as")},
                result="success",
            )
        return response
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "decision": body.decision,
            "target_kind": result["proposal"]["target_kind"],
            "action": result["proposal"]["action"],
            "item_id": item["id"] if item else None,
            "edited": sorted(edits),
            "note": body.note,
            "widened_from": result.get("widened_from"),
            "as": "decision_owner" if as_decision_owner else None,
        },
        result="success",
    )
    return response


def _approve_skill(
    proposal_id: str,
    body: MemoryProposalDecisionIn,
    reviewer: _Reviewer,
    request: Request,
    background_tasks: BackgroundTasks,
) -> MemoryDecisionOut:
    from functools import partial

    from anyio import from_thread

    from app.services.skill_apply import SkillApplyError, apply_skill, ensure_approvable

    if reviewer.curated is not None:
        raise _review_error(ReviewError("not_a_curator", 403))
    proposals = improvement_proposals_repo()
    try:
        with memory_items_repo().transaction() as conn:
            locked = proposals.lock(proposal_id, conn=conn)
            if locked is None:
                raise HTTPException(status_code=404, detail={"error": "proposal_not_found"})
            ensure_approvable(locked)
            applied = from_thread.run(
                partial(
                    apply_skill,
                    locked,
                    user=reviewer.user,
                    groups=body.groups or [],
                    request=request,
                    background_tasks=background_tasks,
                    conn=None,
                )
            )
            result = decide(
                proposal_id,
                decision="approve",
                actor_id=reviewer.id,
                note=body.note,
                curated=reviewer.curated,
                within=conn,
                skill_applied=applied,
            )
    except SkillApplyError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail}) from exc
    except ReviewError as exc:
        raise _review_error(exc) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "decision": "approve",
            "target_kind": TARGET_KIND_SKILL,
            "action": result["proposal"]["action"],
            "destination": applied.get("destination"),
            "entity_id": applied.get("entity_id"),
            "groups": list(applied.get("groups") or []),
            "groups_failed": list(applied.get("groups_failed") or []),
            "note": body.note,
        },
        result="success",
    )
    decided = _proposal_or_404(proposal_id)
    return MemoryDecisionOut(proposal=_proposal(decided, reviewer), item=None, annotation=None)


@router.put("/proposals/{proposal_id}/cosign", response_model=MemoryProposalOut)
def cosign_memory_proposal(
    proposal_id: str, body: MemoryCosignIn, reviewer: _Reviewer = Depends(_reviewer)
) -> MemoryProposalOut:
    """Co-sign a memory proposal for one of its domains: "Looks right for Sales". Domain curators only.

    For a proposal that names several domains when no one curates all of them, so an admin decides it. A curator
    of one of those domains records that it looks right for that domain; the proposal lists it in `cosigns`
    (one per domain, a later co-sign for the same domain replaces the earlier one) and the admin still approves
    or rejects. `403 not_a_curator` for a domain the caller
    does not curate or the proposal does not name, `409 proposal_not_open` once it is decided, and
    `409 curator_decides` when the caller may decide it themselves, and `409 proposal_changed` when its statement or
    domains changed meanwhile; an admin decides instead of co-signing (`409 admin_decides`). A co-sign is tied to
    the statement it approved: once the statement is edited or merged, or the domain is dropped, it is no longer
    listed.
    """
    if reviewer.curated is None:
        raise HTTPException(status_code=409, detail={"error": "admin_decides"})
    row = _proposal_or_404(proposal_id)
    if not reviewer.sees_proposal(row):
        raise _forbidden()
    if row["status"] not in OPEN_STATUSES or row["target_kind"] != TARGET_KIND_MEMORY:
        raise HTTPException(status_code=409, detail={"error": "proposal_not_open"})
    named = {str(d) for d in (row.get("payload") or {}).get("domain_ids") or []}
    if body.domain_id not in named or body.domain_id not in reviewer.curated:
        raise _forbidden()
    if reviewer.may_decide(row):
        raise HTTPException(status_code=409, detail={"error": "curator_decides"})
    statement = str((row.get("payload") or {}).get("statement") or "")
    entry = {
        "user_id": reviewer.id,
        "at": datetime.now(UTC).isoformat(),
        "statement": statement_fingerprint(statement),
    }
    if not improvement_proposals_repo().add_cosign(proposal_id, body.domain_id, entry, statement=statement):
        raise HTTPException(status_code=409, detail={"error": "proposal_changed"})
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_cosign",
        resource=f"improvement_proposal:{proposal_id}",
        params={"domain_id": body.domain_id},
        result="success",
    )
    fresh = _proposal_or_404(proposal_id)
    return _proposal(fresh, reviewer, withhold_evidence=reviewer.withholds_proposal_quotes(fresh))


@router.put("/proposals/{proposal_id}/statement", response_model=MemoryStatementEditOut)
@refreshes_admin_queue
def edit_memory_proposal_statement(
    proposal_id: str, body: MemoryStatementEditIn, reviewer: _Reviewer = Depends(_reviewer)
) -> MemoryStatementEditOut:
    """Replace the statement (and optionally the title) of a waiting memory proposal and check it again.

    Needs a person's credential and the right to decide the proposal: an admin, or a curator of every one of its
    domains. Only a memory proposal that is drafted, unverified or verified can be edited; one whose checks are
    running (`409 proposal_evaluating`) or that was decided (`409 proposal_not_open`) cannot.
    `expected_statement` is the statement the editor started from; if the proposal's statement is different now,
    someone edited it first and the answer is `409 statement_changed`.
    The checks the check runner drafted are retired so they are drafted again from the new statement (checks a
    reviewer wrote are kept), the proposal goes back to `drafted`, and the check run is requested. `checks` says
    what happens next: `queued`, `waiting` (the next check tick picks it up), `budget_spent` (it runs once the
    daily check budget resets) or `disabled` (checks are off or the budget is 0, so nothing runs until an admin
    changes that). `expected_title` guards a title change the way `expected_statement` guards the statement.
    """
    try:
        result = edit_statement(
            proposal_id,
            expected_statement=body.expected_statement,
            statement=body.statement,
            title=body.title,
            expected_title=body.expected_title,
            discard_original=body.discard_original,
            curated=reviewer.curated,
            actor_id=reviewer.id,
        )
    except ReviewError as exc:
        raise _review_error(exc) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_statement_edited",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "edited": result["edited"],
            "retired_checks": result["retired_checks"],
            "original_discarded": result["discarded_original"],
            "checks": result["checks"],
            "statement_chars": len(result["proposal"]["payload"]["statement"]),
        },
        result="success",
    )
    return MemoryStatementEditOut(
        proposal=_proposal(
            result["proposal"],
            reviewer,
            withhold_evidence=reviewer.withholds_proposal_quotes(result["proposal"]),
            can_decide=reviewer.may_decide(result["proposal"]),
        ),
        retired_checks=result["retired_checks"],
        checks=result["checks"],
    )


@router.post("/proposals/{proposal_id}/merge", response_model=MemoryProposalMergeOut)
@refreshes_admin_queue
def merge_memory_proposal(
    proposal_id: str, body: MemoryProposalMergeIn, reviewer: _Reviewer = Depends(_reviewer)
) -> MemoryProposalMergeOut:
    """Merge another waiting memory proposal into this one, which keeps the given combined statement.

    For two proposals that state one piece of knowledge, such as a recipe and its caveat. Needs a person's
    credential and the right to decide both: an admin, or a curator of every domain they name. Both must be waiting
    memory proposals that are not being checked (`409 proposal_evaluating`, `409 proposal_not_open`), name the same
    domains (`422 different_domains`) and the same scope (`422 different_scope`), and be the same action on the
    same target: two `create`s, or two `update`s of one item, neither naming a contradicted item
    (`422 not_mergeable`). This proposal keeps both
    evidence sets and the reviewer's statement, goes back to `drafted` with the checks drafted for the old
    statement retired, and its checks are requested as after an edit (`checks`). The other proposal closes as
    `merged` with `merged_into` naming this one, so it is never approved or delivered. `expected_statement` and
    `expected_other_statement` are what the reviewer saw; a different current one is `409 statement_changed`.
    """
    try:
        result = merge_proposals(
            proposal_id,
            body.other_id,
            statement=body.statement,
            title=body.title,
            expected_statement=body.expected_statement,
            expected_other_statement=body.expected_other_statement,
            actor_id=reviewer.id,
            curated=reviewer.curated,
        )
    except ReviewError as exc:
        raise _review_error(exc) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.proposals_merged",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "merged": result["merged"],
            "moved_evidence": result["moved_evidence"],
            "retired_checks": result["retired_checks"],
            "checks": result["checks"],
            "statement_chars": len(result["proposal"]["payload"]["statement"]),
        },
        result="success",
    )
    return MemoryProposalMergeOut(
        proposal=_proposal(
            result["proposal"],
            reviewer,
            withhold_evidence=reviewer.withholds_proposal_quotes(result["proposal"]),
            can_decide=reviewer.may_decide(result["proposal"]),
        ),
        merged=result["merged"],
        moved_evidence=result["moved_evidence"],
        retired_checks=result["retired_checks"],
        checks=result["checks"],
    )


def _volatile_count_error(proposal_id: str, new_text: str | None) -> HTTPException:
    payload = (improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation()) or {}).get(
        "payload"
    ) or {}
    counts = volatile_counts_for(payload, new_text if new_text is not None else payload.get("new_text"))
    return HTTPException(status_code=422, detail={"error": "volatile_count", "counts": counts})


@router.get("/items", response_model=MemoryItemListResponse)
def list_memory_items(
    status: ItemStatus | None = Query(None),
    domain_id: list[str] | None = Query(None),
    verification: list[ItemVerification] | None = Query(None),
    q: str | None = Query(None, max_length=200),
    cursor: str | None = Query(None, max_length=300),
    limit: int = Query(50, ge=1, le=200),
    reviewer: _Reviewer = Depends(_reviewer),
) -> MemoryItemListResponse:
    """Memory items in the store, last updated first. Admins see all; a domain curator sees items in their domains.

    `domain_id` and `verification` may repeat and keep the items matching any of the given values. `q` keeps the
    items whose title or statement contains every word of it. `cursor` (the `next_cursor` of the previous page)
    pages through the list. `total` counts every matching item, and `status_counts`, `domain_counts` and
    `verification_counts` count the items each value of that filter would show with the other filters kept.
    """
    filters = ItemFilter(
        status=status,
        domain_ids=tuple(domain_id or ()),
        verifications=tuple(verification or ()),
        query=q.strip() if q and q.strip() else None,
        visible_domain_ids=None if reviewer.curated is None else tuple(sorted(reviewer.curated)),
    )
    repo = memory_items_repo()
    reader = MemoryReader.organisation()
    rows = repo.page_items(filters, limit=limit + 1, after=_decode_cursor(cursor), reader=reader)
    page = rows[:limit]
    counts = repo.item_facet_counts(filters, reader=reader)
    hidden = _hidden_proposals(reviewer, [r.get("proposal_id") for r in page])
    sharing = DomainSharing.load()
    return MemoryItemListResponse(
        items=[_item(r, hidden, sharing) for r in mark_disputed(page)],
        next_cursor=_encode_item_cursor(page[-1]) if len(rows) > limit else None,
        total=counts.status.get(status, 0) if status else sum(counts.status.values()),
        status_counts=counts.status,
        domain_counts=counts.domain,
        verification_counts=counts.verification,
    )


@router.get("/items/{item_id}", response_model=MemoryItemDetailOut)
def get_memory_item(item_id: str, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryItemDetailOut:
    """One memory item with its revision history and evidence. Admins, or a curator of one of its domains.

    An admin sees every revision; a curator sees the revisions written while the item was in a domain they curate.
    `evidence` is the evidence of the proposals behind those revisions, newest first, at most 50 rows; a curator
    never sees the evidence of a proposal an admin moved over from the semantic layer.
    """
    row = mark_disputed([_item_or_404(item_id)])[0]
    if not reviewer.sees(row["domain_ids"]):
        raise _forbidden()
    revisions = [
        r
        for r in memory_items_repo().list_revisions(item_id, reader=MemoryReader.organisation())
        if reviewer.sees(r["domain_ids"])
    ]
    proposal_ids = list(dict.fromkeys(r["proposal_id"] for r in revisions if r.get("proposal_id")))
    hidden = _hidden_proposals(reviewer, [row.get("proposal_id"), *proposal_ids])
    evidence = improvement_proposals_repo().evidence_for_proposals(
        [pid for pid in proposal_ids if pid not in hidden],
        limit=ITEM_EVIDENCE_SHOWN,
        reader=MemoryReader.organisation(),
    )
    names = _user_names(
        [*(e.get("user_id") for e in evidence), *(r.get("created_by") for r in revisions), row.get("retired_by")]
    )
    open_proposals = _open_proposals(item_id, reviewer)
    return MemoryItemDetailOut.model_validate(
        {
            **_item(row, hidden, DomainSharing.load()).model_dump(),
            "retirement": _retirement(row, reviewer, names),
            "revisions": [_revision(r, hidden, names) for r in revisions],
            "evidence": []
            if reviewer.withholds_quotes(row["domain_ids"])
            else _evidence_list(evidence, names, reviewer),
            "open_proposals": open_proposals,
            "failing_proposal_id": _failing_proposal_id(item_id, open_proposals),
        }
    )


@router.get("/items/{item_id}/usage", response_model=MemoryItemUsageResponse)
def get_memory_item_usage(
    item_id: str,
    limit: int = Query(50, ge=1, le=200),
    reviewer: _Reviewer = Depends(_reviewer),
) -> MemoryItemUsageResponse:
    """Conversations that received or retrieved this memory item, with session analysis's outcome for each.

    Admins, or a curator of one of its domains. Newest first. `totals` counts distinct conversations: all of them,
    those that were delivered or retrieved the item, those session analysis judged successful, and those it has
    analysed at all. `conversation_url` follows the evidence rule: the chat's owner opens the chat, an admin the
    audited transcript.
    """
    row = _item_or_404(item_id)
    if not reviewer.sees(row["domain_ids"]):
        raise _forbidden()
    usage_repo = memory_item_usage_repo()
    rows = usage_repo.usage_for_item(item_id, limit=limit, reader=MemoryReader.organisation())
    chats = chats_by_id(chat_thread_ids(rows), chat_access)
    usage = [
        MemoryItemUsageOut.model_validate(
            {
                **_fields(MemoryItemUsageOut, r, "first_seen_at"),
                "conversation_url": _conversation_url(r, reviewer, chats),
            }
        )
        for r in rows
    ]
    return MemoryItemUsageResponse(
        usage=usage,
        totals=MemoryItemUsageTotalsOut.model_validate(
            usage_repo.usage_totals(item_id, reader=MemoryReader.organisation())
        ),
    )


@router.get("/reach", response_model=MemoryReachPreviewOut)
def preview_memory_reach(
    scope: str = Query("all", max_length=200),
    domain_id: list[str] | None = Query(None, max_length=50),
    reviewer: _Reviewer = Depends(proposal_reviewer),
) -> MemoryReachPreviewOut:
    """Who an item with this scope and these domains would reach, as `shared_with` says it on proposals and items.

    Admins, or a curator of every domain asked about, or, while business-owner routing is on, a Decision Owner of
    every one (`403 not_a_curator` otherwise). Used by the Approve dialog before a decision.
    `reaches_almost_no_one` is true when the scope names a group that cannot read the
    domains.
    """
    if reviewer.curated is not None and (
        not (reviewer.curated or reviewer.decided) or not set(domain_id or []) <= reviewer.curated | reviewer.decided
    ):
        raise _forbidden()
    shared = DomainSharing.load().describe(scope, domain_id or [])
    return MemoryReachPreviewOut(
        shared_with=MemorySharedWithOut.model_validate(shared.as_dict()),
        reaches_almost_no_one=bool(shared.narrowed_by) or (scope != "all" and shared.kind == "admins_only"),
    )


@router.post("/items/{item_id}/retire", response_model=MemoryItemOut)
@refreshes_admin_queue
def retire_memory_item(item_id: str, body: MemoryRetireIn, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryItemOut:
    """Retire a memory item so it is no longer delivered. Its history is kept.

    A curator retires only an item whose domains are all domains they curate. Open retire proposals for the item
    close as applied, since what they propose is done, and an unchanged proposal opened because the item's re-check
    failed closes as rejected, since retiring is one of the two answers it asks for; other open proposals stay in
    Review. Each item's `open_proposals` says which way retiring closes each one (`closes_on_retire`).
    Retiring an item that is already retired answers `409 target_not_active` and still closes any of those proposals
    left open.
    """
    try:
        retired = retire_item(
            item_id,
            curated=reviewer.curated,
            actor_id=reviewer.id,
            note=body.note,
            expected_revision=body.expected_revision,
        )
    except ReviewError as exc:
        if exc.code == "target_not_active" and _close_retire_proposals(item_id, reviewer, body.note):
            invalidate_counts()
            request_refresh()
        raise _review_error(exc) from exc
    _close_retire_proposals(item_id, reviewer, body.note, always_audit=True)
    return _item(retired, _hidden_proposals(reviewer, [retired.get("proposal_id")]), DomainSharing.load())


def _close_retire_proposals(
    item_id: str, reviewer: _Reviewer, note: str | None, *, always_audit: bool = False
) -> list[str]:
    closed = close_retire_proposals(item_id, actor_id=reviewer.id, curated=reviewer.curated)
    if closed or always_audit:
        log_safe(
            user_id=reviewer.id,
            action="memory.item_retire",
            resource=f"memory_item:{item_id}",
            params={"note": note, "closed_proposals": closed},
            result="success",
        )
    return closed


@router.get("/checks", response_model=MemoryCheckListResponse)
def list_memory_checks(
    proposal_id: str | None = Query(None),
    item_id: str | None = Query(None),
    status: CheckStatus = Query("active"),
    limit: int = Query(50, ge=1, le=200),
    reviewer: _Reviewer = Depends(_reviewer),
) -> MemoryCheckListResponse:
    """Memory checks, oldest first; a domain curator sees those whose proposal and item are each in their domains."""
    if proposal_id is not None and reviewer.curated is not None:
        proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
        if proposal is not None and not reviewer.sees_proposal(proposal):
            return MemoryCheckListResponse(checks=[])
    rows = memory_checks_repo().list_checks(
        proposal_id=proposal_id,
        item_id=item_id,
        status=status,
        limit=limit,
        domain_ids=None if reviewer.curated is None else sorted(reviewer.curated),
        reader=MemoryReader.organisation(),
    )
    hidden = _hidden_check_proposals(rows, reviewer)
    return MemoryCheckListResponse(checks=[_check(r) for r in rows if r.get("proposal_id") not in hidden])


@router.get("/checks/{check_id}", response_model=MemoryCheckDetailOut)
def get_memory_check(check_id: str, reviewer: _Reviewer = Depends(_reviewer)) -> MemoryCheckDetailOut:
    """One memory check with its latest 20 runs, newest first, for an admin or a curator of its proposal's and item's domains."""
    repo = memory_checks_repo()
    row = repo.get_check(check_id, reader=MemoryReader.organisation())
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "check_not_found"})
    if not _sees_check(reviewer, row):
        raise _forbidden()
    if _hidden_check_proposals([row], reviewer):
        raise _content_hidden()
    reader = MemoryReader.organisation()

    def summarised(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**r, "summary": summarise_run(r, repo.attempts_for_run(r["id"], reader=reader))} for r in runs]

    rows = summarised(repo.runs_for_check(check_id, limit=CHECK_RUNS_SHOWN, reader=reader))
    compared = summarised(
        repo.runs_for_check(check_id, limit=LATEST_COMPARED_RUNS, roles=COMPARED_ROLES, reader=reader)
    )
    return MemoryCheckDetailOut.model_validate(
        {
            **_check(row).model_dump(),
            "runs": [_check_run(r) for r in rows],
            "latest": _latest_check_run(compared, reader, row.get("proposal_id")),
        }
    )


@router.post("/proposals/{proposal_id}/evaluations", response_model=MemoryEvaluationQueuedOut, status_code=202)
def request_memory_proposal_evaluation(
    proposal_id: str, reviewer: _Reviewer = Depends(_reviewer)
) -> MemoryEvaluationQueuedOut:
    """Queue an unverified or verified memory proposal, or a skill proposal while skill checks and apply are on, so
    the next check tick evaluates it again."""
    from src.session_analysis.skill_checks import checked_target_kinds

    row = _proposal_or_404(proposal_id)
    if not reviewer.sees_proposal(row):
        raise _forbidden()
    if _hidden_ids([row], reviewer):
        raise _content_hidden()
    requeued = row["status"] in REEVALUABLE_STATUSES and improvement_proposals_repo().requeue_for_evaluation(
        proposal_id, statuses=REEVALUABLE_STATUSES, target_kinds=checked_target_kinds()
    )
    if not requeued:
        raise HTTPException(status_code=409, detail={"error": "proposal_not_reevaluable"})
    log_safe(
        user_id=reviewer.id,
        action="memory_check.evaluation_requested",
        resource=f"improvement_proposal:{proposal_id}",
        params={"previous_status": row["status"]},
        result="success",
    )
    return MemoryEvaluationQueuedOut(proposal_id=proposal_id, status="drafted")


@admin_router.post("/proposals/{proposal_id}/retargeting", response_model=MemoryProposalOut, status_code=201)
@refreshes_admin_queue
def retarget_memory_proposal(
    proposal_id: str,
    body: MemoryRetargetIn,
    reviewer: _Reviewer = Depends(_reviewer),
    _admin: dict = Depends(require_admin),
) -> MemoryProposalOut:
    """Move an open semantic-layer proposal to memory. Admins only.

    The semantic proposal is closed as rejected (`policy_decision` `retargeted`) and a memory `create` proposal
    opens with its evidence, the given `statement` (default: the proposed `new_text`) and `domain_ids`. The new
    proposal stays admin-only, because its evidence may quote conversations about data a domain's curators cannot
    read. Only `to: "memory"` is supported.
    """
    try:
        created = retarget_to_memory(
            proposal_id, actor_id=reviewer.id, statement=body.statement, domain_ids=list(body.domain_ids)
        )
    except ReviewError as exc:
        raise _review_error(exc) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_retargeted",
        resource=f"improvement_proposal:{proposal_id}",
        params={"from": proposal_id, "to": created["id"], "domain_ids": list(body.domain_ids)},
        result="success",
    )
    return _proposal(created, reviewer, withhold_evidence=reviewer.withholds_proposal_quotes(created))


@admin_router.post("/autopilot/runs", response_model=MemoryAutopilotRunOut)
@refreshes_admin_queue
def run_memory_autopilot(body: MemoryAutopilotRunIn, _admin: dict = Depends(require_admin)) -> MemoryAutopilotRunOut:
    """Let Agnes judge open memory proposals now. Admins only; `404` while `brain_autopilot` is off.

    Goes through every open memory proposal, oldest first, and judges up to `limit` of them with one model call
    each: an approved one is stored by Agnes, a rejected one closes with the reason in `decision_note`. A conflict,
    a proposal naming an agreed metric or glossary term, or one that widens an item is held for people instead
    (a conflict also gets its decision request), except a conflict settled by agreement: when more people
    independently back one newer version than the stored item and every other version, and no person has settled
    that item, the version is applied and the other conflicts on the item are rejected; only the proposal the run
    reached is counted, under `approved` or `rejected`. A run makes at most `limit` such agreement model calls.
    `remaining` counts the open proposals this run did not reach.
    Before judging, an open source gap that carries `resolve_conflict` is turned into a memory contradiction, or
    merged into the open contradiction about the same stored item; `repaired` lists both.
    With `rejected: true` it instead reopens up to `limit` proposals Agnes rejected and judges them again.
    """
    if not autopilot_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    swept = autopilot_rejudge(limit=body.limit) if body.rejected else autopilot_sweep(limit=body.limit)
    log_safe(
        user_id=_admin.get("id"),
        action="memory.autopilot_run",
        resource="improvement_proposal:*",
        params={
            "rejudged": body.rejected,
            **{key: swept.get(key, 0) for key in ("open", "remaining", "approved", "rejected", "held", "error")},
            "converted": len((swept.get("repaired") or {}).get("converted") or []),
            "merged": len((swept.get("repaired") or {}).get("merged") or []),
        },
        result="success",
    )
    return MemoryAutopilotRunOut(**{key: value for key, value in swept.items() if key != "status"})


@admin_router.post("/autopilot/widenings", response_model=MemoryReachWideningOut)
@refreshes_admin_queue
def widen_memory_reach(body: MemoryReachWideningIn, _admin: dict = Depends(require_admin)) -> MemoryReachWideningOut:
    """Widen group-kept company memory to everyone. Admins only; `404` while `brain_autopilot` is off.

    Runs only when `corporate_memory_v2.autopilot_reach` is `everyone` (`409` `autopilot_reach_is_groups`
    otherwise). Every active memory item kept for a group gets a new revision that reaches everyone, and every
    open memory proposal kept for a group is proposed for everyone, so applying it does not narrow the item
    again. An item or proposal stays as it is when it is in a domain listed under
    `corporate_memory_v2.sensitive_domains`, when its title or statement holds a secret, or when it came from a
    private conversation, or when it is linked to a deleted domain; `kept` lists each with its reason. Each widened item or proposal is audited as
    `memory.reach_widened`. Safe to re-run: what already reaches everyone is left alone. With `dry_run: true`
    nothing changes and the response lists what would.
    """
    if not autopilot_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    if not reaches_everyone():
        raise HTTPException(status_code=409, detail={"error": "autopilot_reach_is_groups"})
    widening = widen_to_everyone(actor_id=_admin.get("id"), dry_run=body.dry_run)
    log_safe(
        user_id=_admin.get("id"),
        action="memory.reach_widening_run",
        resource="memory_item:*",
        params={
            "dry_run": body.dry_run,
            "widened_items": len(widening.items),
            "widened_proposals": len(widening.proposals),
            "kept_narrow": len(widening.kept),
        },
        result="success",
    )
    return MemoryReachWideningOut(**widening.to_dict())


@admin_router.post("/proposals/{proposal_id}/promotion", response_model=MemoryProposalOut)
@refreshes_admin_queue
def promote_source_gap(
    proposal_id: str,
    body: MemorySourceGapPromotionIn,
    reviewer: _Reviewer = Depends(_reviewer),
    _admin: dict = Depends(require_admin),
) -> MemoryProposalOut:
    """Promote an open source gap into a proposal reviewers decide. Admins only.

    `to: "memory"` (the default) turns the gap into a memory proposal in Review, keeping its id, evidence and rule
    statement, and queues its memory checks; `statement` and `domain_ids` replace the gap's own when given. Like a
    proposal moved over from the semantic layer, it stays admin-only, because its evidence may quote conversations
    about data a domain's curators cannot read.
    `to: "semantic_model"` opens a semantic-layer proposal at `address` with `op` and `new_text`, copies the gap's
    evidence onto it and closes the gap (`policy_decision` `promoted`). Answers with the proposal that now waits
    for review.
    """
    try:
        if body.to == TO_MEMORY:
            promoted = promote_to_memory(
                proposal_id, actor_id=reviewer.id, statement=body.statement, domain_ids=body.domain_ids
            )
        else:
            if not body.address or body.op is None:
                raise HTTPException(status_code=422, detail={"error": "address_and_op_required"})
            promoted = promote_to_semantic_model(
                proposal_id,
                actor_id=reviewer.id,
                edit=SemanticEdit(address=body.address, op=body.op, new_text=body.new_text or ""),
            )
    except ReviewError as exc:
        raise _review_error(exc) from exc
    except AnnotationReviewError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail}) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.source_gap_promoted",
        resource=f"improvement_proposal:{proposal_id}",
        params={"to": body.to, "proposal_id": promoted["id"], "statement_edited": bool(body.statement)},
        result="success",
    )
    return _proposal(promoted, reviewer, withhold_evidence=reviewer.withholds_proposal_quotes(promoted))


@router.post("/proposals/{proposal_id}/decision-owners", response_model=MemoryProposalOut)
@refreshes_admin_queue
def pass_memory_proposal_to_owners(
    proposal_id: str, body: MemoryPassedToOwnersIn, reviewer: _Reviewer = Depends(proposal_reviewer)
) -> MemoryProposalOut:
    """Ask the Decision Owners of a memory proposal's domains to decide it, with a short reason. Only a curator who
    may decide it (`403 not_a_curator`). A Decision Owner of every one of its domains may then approve or reject it
    on the Review list, where those owners see it, and it is never approved automatically while it waits; its
    evidence quotes stay withheld from a Decision Owner who does not curate it. `409 already_passed` once passed
    on, `409 proposal_decided` once decided. `404 not_found` while business-owner routing
    (`memory_business_owner_routing`) is off.
    """
    try:
        row = pass_to_owners(proposal_id, actor_id=reviewer.id, curated=reviewer.curated, reason=body.reason)
    except HandoffError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code}) from exc
    log_safe(
        user_id=reviewer.id,
        action="memory.proposal_passed_to_owners",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "domain_ids": sorted((row.get("payload") or {}).get("domain_ids") or []),
            "reason": ((row.get("payload") or {}).get(PASSED_TO_OWNERS_KEY) or {}).get("reason"),
        },
        result="success",
    )
    return _proposal(
        row, reviewer, withhold_evidence=reviewer.withholds_proposal_quotes(row), can_decide=reviewer.may_decide(row)
    )
