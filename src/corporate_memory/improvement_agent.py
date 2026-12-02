from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.worker.kinds_session_data_requests import FILED_OUTCOMES, file_found_report
from connectors.llm.exceptions import LLMRateLimitError, LLMTimeoutError
from src.observability.brain_step import Step, brain_step
from src.anonymization import redact_contact_details
from src.company_decisions.memory_conflicts import file_for_proposal
from src.corporate_memory.autopilot import APPROVED, REJECTED, Judging, autopilot_on, settle_quietly
from src.corporate_memory.backlog_regroup import regroup_backlog
from src.corporate_memory.briefs import ACCESS_SUBJECT, ADMIN_SUBJECTS, join_brief
from src.corporate_memory.check_recovery import same_as_item
from src.corporate_memory.checks import checks_disabled_reason
from src.corporate_memory.conflict_owner import (
    RESOLVE_CONFLICT,
    STATEMENT_AUTHOR_KEY,
    authored_by,
    could_settle,
    decision_owner,
    is_conflict,
    is_owner_update,
    on_owner_path,
    owner_words,
    statement_author,
)
from src.corporate_memory.conflict_reports import (
    covers,
    disputed_item_ids,
    is_held,
    note_version,
    open_conflict_ids,
    shareable,
)
from src.corporate_memory.evidence_attach import add_evidence_in, announce_gave_way
from src.corporate_memory.improvement_decision import (
    ACCOUNT_LEVEL_LLM_ERRORS,
    MAX_STATEMENT_CHARS,
    Decision,
    decide_signal,
    fallback_decision,
    within_ceiling,
)
from src.corporate_memory.improvement_prompt import (
    STATEMENT_FINDING,
    STATEMENT_RULE,
    collapse,
    with_defined_term_rule,
)
from src.corporate_memory.knowledge_scope import (
    OUTSIDE_LISTED_REASON,
    TEAM_HINT,
    TEAM_HINT_CHOICES_KEY,
    TEAM_HINT_GROUP_KEY,
    AuthorScope,
    author_scope,
    load_knowledge_groups,
    outside_team_reason,
    team_hint_scope_on,
    team_scope,
    team_scope_reason,
)
from src.corporate_memory.personal_capture import route_pending_personal
from src.corporate_memory.policy import (
    AUTO_ACTIONS,
    CONFLICT_AWARE_KEY,
    DEFINED_TERMS_KEY,
    IMPROVEMENT_AGENT_ACTOR,
    ORG_WIDE_HINT,
    OUTSIDE_LISTED_GROUPS_KEY,
    OWNER_ACTIONS,
    SCOPE_HELD_KEY,
    SCOPE_KEEPING_ACTIONS,
    TEAM_EVIDENCE_KEY,
)
from src.corporate_memory.promotion import settle_promotions_quietly
from src.corporate_memory.proposal_combine import (
    COMBINABLE_ACTION,
    MAX_COMBINE_CANDIDATES,
    combinable,
    judge_combination,
)
from src.corporate_memory.question_join import QuestionGroups, join_question
from src.corporate_memory.remark_sort import Placement, sort_remark
from src.corporate_memory.retrieval import Candidate, CandidateIndex, load_candidates, load_rejected_candidates
from src.corporate_memory.review import auto_apply_if_allowed, combine_into
from src.corporate_memory.reach import sensitive_domain_ids, reaches_everyone, widened_scope_for
from src.corporate_memory.scope import ALL, MemoryReader
from src.corporate_memory.source_gaps import (
    DEFINITIONS_UNREADABLE,
    GAP_FIX,
    GAP_KNOWLEDGE,
    SOURCE_GAP,
    belongs_to_semantic_layer,
    defined_terms_named,
    gap_kind,
    load_defined_terms,
    load_semantic_coverage,
)
from src.corporate_memory.team_pick import pick_team
from src.grant_scopes import EVERYONE
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import (
    improvement_proposals_repo,
    memory_domains_repo,
    memory_items_repo,
    memory_signal_placements_repo,
    memory_signals_repo,
    resource_grants_repo,
    resource_source_tags_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.improvement_proposals_pg import (
    DIRECT_SIGNAL_KEY,
    EVIDENCE_KIND_PROMOTION,
    OPEN_STATUSES,
    PROMOTION_WITHDRAWN,
    REOPENS_PROPOSAL_KEY,
    SIGNAL_WITHDRAWN,
    TARGET_KIND_MEMORY,
    TARGET_KIND_SOURCE_GAP,
    normalise_statement,
)
from src.repositories.memory_item_links_pg import PROMOTION_SOURCE
from src.repositories.memory_signal_placements_pg import PLACES
from src.repositories.memory_signals_pg import ITEM_REPORT_SOURCE, KAI_MEMORY_SOURCE, ORIGIN_SESSION_ANALYSIS
from src.semantic.metric_owner_routes import metric_id_for_entities
from src.service_accounts import HUMAN_KIND
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

logger = logging.getLogger(__name__)

MAX_SIGNALS_PER_RUN = 200
BACKLOG_ONLY_SECONDS = 240
CONVERSATION_PAGE_SIZE = 200
MIN_CALL_SECONDS = 5.0
DIRECT_LEASE_SECONDS = 300
DIRECT_MAX_ATTEMPTS = 3
OWNER_OFFERED_KEY = "owner_offered"
SKIPPED_KINDS = frozenset({"knowledge_missing"})
RULE_ACTIONS = frozenset({"create", "update", "resolve_conflict"})
MEMORY_DOMAIN_RESOURCE = "memory_domain"
PROPOSAL_NOT_OPEN = "proposal_not_open"
MATCHES_REJECTED = "matches_rejected"
REOPEN_MIN_NEW_USERS = 2
ROUTED_AS_MEMORY_KEY = "routed_as_memory"
OFFERED_FOR_KEY = "offered_for"
SORTED_KINDS = frozenset({SOURCE_GAP, "knowledge_missing"})
SORTED_KEY = "_sorted"
RULE_KIND = "user_taught"


class _Stop(Exception):
    pass


def normalise(text: str) -> str:
    return normalise_statement(text)


def _entities(signal: dict) -> list[str]:
    cleaned = (redact_contact_details(collapse(entity)) for entity in signal.get("entities") or [])
    return [entity for entity in cleaned if entity]


def _evidence(signal: dict) -> dict[str, Any]:
    promoted = signal.get("source") == PROMOTION_SOURCE
    return {
        "evidence_kind": EVIDENCE_KIND_PROMOTION if promoted else "signal",
        "source": signal["source"],
        "thread_id": signal["thread_id"],
        "user_id": signal.get("user_id"),
        "signal_kind": None if promoted else signal.get("signal_kind"),
        "statement": signal.get("statement") or "",
        "evidence_quote": "" if promoted else signal.get("evidence_quote") or "",
        "conversation_end": signal.get("conversation_end"),
        "confirmed_by_user": signal.get("confirmed_by_user"),
        "approved_upstream": signal.get("approved_upstream"),
        "agent_id": signal.get("agent_id"),
        DIRECT_SIGNAL_KEY: signal.get(DIRECT_SIGNAL_KEY),
    }


def _domain_readers() -> dict[str, set[str]]:
    readers: dict[str, set[str]] = {}
    for grant in resource_grants_repo().list_all(resource_type=MEMORY_DOMAIN_RESOURCE):
        reader = EVERYONE if grant.get("scope") == EVERYONE else grant["group_name"]
        readers.setdefault(grant["resource_id"], set()).add(reader)
    return readers


def _offered_domains() -> list[dict[str, Any]]:
    readers = _domain_readers()
    return [
        {"id": d["id"], "name": d["name"], "description": d.get("description"), "readers": sorted(readers[d["id"]])}
        for d in memory_domains_repo().list(limit=200)
        if d["id"] in readers
    ]


def _target_kind(signal: dict) -> str:
    if signal.get(ROUTED_AS_MEMORY_KEY):
        return TARGET_KIND_MEMORY
    return TARGET_KIND_SOURCE_GAP if signal.get("signal_kind") == SOURCE_GAP else TARGET_KIND_MEMORY


def _as_contradiction(decision: Decision, signal: dict) -> dict:
    if decision.action != RESOLVE_CONFLICT or not decision.target_id or decision.fallback:
        return signal
    return {**signal, ROUTED_AS_MEMORY_KEY: True}


def _fix_gap(decision: Decision, signal: dict) -> Decision:
    filed = fallback_decision(signal, decision.reason)
    return replace(
        filed, title=decision.title or filed.title, statement=decision.statement or filed.statement, fallback=False
    )


def _gap_route(statement_kind: str, entities: list[str], subject_kind: str | None = None) -> dict[str, Any]:
    if subject_kind in ADMIN_SUBJECTS:
        return {"gap_kind": GAP_FIX, "metric_id": None}
    if statement_kind != STATEMENT_FINDING:
        return {"gap_kind": GAP_KNOWLEDGE}
    return {"gap_kind": GAP_FIX, "metric_id": metric_id_for_entities(entities)}


def _target_scope(decision: Decision) -> str | None:
    if decision.action not in SCOPE_KEEPING_ACTIONS or not decision.target_id:
        return None
    target = memory_items_repo().get(decision.target_id, reader=MemoryReader.organisation())
    return str(target["scope"]) if target else None


def _proposed_scope(decision: Decision, author: AuthorScope) -> str:
    return _target_scope(decision) or author.scope


def _connection_domain_ids(connection_id: str) -> list[str]:
    tags = resource_source_tags_repo().list_for_source(connection_id)
    return [t["resource_id"] for t in tags if t["resource_type"] == MEMORY_DOMAIN_RESOURCE]


def _domain_ids(decision: Decision, signal: dict) -> list[str]:
    if signal.get("source") == KAI_MEMORY_SOURCE:
        return _connection_domain_ids(signal["source_ref"])
    return list(decision.domain_ids)


def _with_reported_item(
    ranked: list[tuple[Candidate, float]], signal: dict, index: CandidateIndex
) -> list[tuple[Candidate, float]]:
    if signal.get("source") != ITEM_REPORT_SOURCE or not signal.get("thread_id"):
        return ranked
    item = index.get("item", str(signal["thread_id"]))
    if item is None or any(c.kind == "item" and c.id == item.id for c, _ in ranked):
        return ranked
    return [(item, 1.0), *ranked]


def _report_fallback(decision: Decision, signal: dict, index: CandidateIndex) -> Decision:
    if not decision.fallback or signal.get("source") != ITEM_REPORT_SOURCE or not signal.get("thread_id"):
        return decision
    item = index.get("item", str(signal["thread_id"]))
    if item is None:
        return decision
    context = f"{decision.statement} (a reported problem with the item: {collapse(item.statement)})"
    return replace(decision, statement=within_ceiling(context))


def _reported_item(signal: dict) -> str | None:
    if signal.get("source") != ITEM_REPORT_SOURCE:
        return None
    return str(signal.get("thread_id") or "")


def _subject_id(signal: dict) -> str:
    return f"{signal.get('source')}/{signal.get('thread_id')}#{signal.get('signal_ordinal')}"


def access_brief(stored: dict | None, placement: Placement | None) -> bool:
    if stored is not None:
        return stored.get("place") == "brief" and stored.get("subject_kind") == ACCESS_SUBJECT
    return placement is not None and placement.place == "brief" and placement.subject_kind == ACCESS_SUBJECT


def _asks(signal: dict) -> bool:
    return signal.get("signal_kind") in SKIPPED_KINDS


def _table_ids() -> list[str]:
    try:
        return [str(t["id"]) for t in table_registry_repo().list_all() if t.get("id")]
    except Exception:
        logger.exception("memory-improvement: could not load the table registry; remarks are sorted without tables")
        return []


class _Run:
    def __init__(self, extractor, *, deadline: float, policy: str | None, embed) -> None:
        self.extractor = extractor
        self.deadline = deadline
        self.policy = policy
        self.proposals = improvement_proposals_repo()
        self.embed = embed
        self.index = CandidateIndex(load_candidates(), embed=embed)
        self.brief_index: CandidateIndex | None = None
        self.question_groups: QuestionGroups | None = None
        self.rejected = {
            kind: CandidateIndex(load_rejected_candidates(target_kind=kind), embed=embed)
            for kind in (TARGET_KIND_MEMORY, TARGET_KIND_SOURCE_GAP)
        }
        self.reopened: set[str] = set()
        self.autopilot = autopilot_on()
        self.reach_everyone = self.autopilot and reaches_everyone()
        self.sensitive_domains = sensitive_domain_ids() if self.reach_everyone else frozenset()
        self.domains = [] if self.autopilot else _offered_domains()
        self.tables = _table_ids() if self.autopilot else []
        groups = user_groups_repo().list_all()
        self.system_groups = frozenset(g["name"] for g in groups if g.get("is_system"))
        self.group_ids = {g["name"]: g["id"] for g in groups if not g.get("is_system")}
        self.author_groups: dict[str, list[str]] = {}
        self.semantic_coverage = load_semantic_coverage()
        loaded_terms = load_defined_terms()
        self.defined_terms = loaded_terms or frozenset()
        self.definitions_unreadable = loaded_terms is None
        self.knowledge_groups = None if self.autopilot else load_knowledge_groups()
        self.team_hint_scope = not self.autopilot and self.knowledge_groups is None and team_hint_scope_on()
        self.judging = Judging(
            extractor=extractor,
            neighbours=lambda query: [c for c, _ in self.index.rank(query) if c.kind == "item"],
            defined_terms=self.defined_terms,
        )
        self.active_people: frozenset[str] | None = None
        self.universal_groups: dict[str, bool] = {}
        self.stats = {
            "conversations": 0,
            "outside_listed_groups": 0,
            "signals": 0,
            "created": 0,
            "source_gaps": 0,
            "joined_conflicts": 0,
            "conflict_versions": 0,
            "attached": 0,
            "combined": 0,
            "no_change": 0,
            "same_as_item": 0,
            "skipped": 0,
            "held_source_gaps": 0,
            "held_findings": 0,
            "matched_rejected": 0,
            "reopened_rejected": 0,
            "auto_applied": 0,
            "agnes_approved": 0,
            "agnes_rejected": 0,
            "held_for_people": 0,
            "teams_picked": 0,
            "fallbacks": 0,
            "failed_conversations": 0,
            "stopped_early": False,
            "direct_signals": 0,
            "direct_exhausted": 0,
            "already_placed": 0,
            **{f"placed_{place}": 0 for place in PLACES},
            "questions_joined": 0,
        }
        self.touched: list[str] = []
        self._last_touched: str | None = None

    def _groups_of(self, user_id: str | None) -> list[str]:
        if not user_id:
            return []
        if user_id not in self.author_groups:
            names = user_group_members_repo().list_group_names_for_user(user_id)
            self.author_groups[user_id] = sorted({n for n in names if n not in self.system_groups})
        return self.author_groups[user_id]

    def _touch(self, proposal_id: str) -> None:
        self._last_touched = proposal_id
        if proposal_id not in self.touched:
            self.touched.append(proposal_id)

    def _after_write(self, proposal_id: str) -> None:
        if self.autopilot:
            self._settle_by_agnes(proposal_id)
            return
        if pick_team(proposal_id):
            self.stats["teams_picked"] += 1
        if auto_apply_if_allowed(proposal_id) is not None:
            self.stats["auto_applied"] += 1
            return
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation())
        if proposal is None or not is_conflict(proposal):
            return
        if decision_owner(proposal) is None or checks_disabled_reason() is not None:
            file_for_proposal(proposal_id)

    def _settle_by_agnes(self, proposal_id: str) -> None:
        settled = settle_quietly(proposal_id, self.judging)
        outcome = settled.outcome if settled is not None else "error"
        if outcome == APPROVED:
            self.stats["agnes_approved"] += 1
        elif outcome == REJECTED:
            self.stats["agnes_rejected"] += 1
        elif outcome == "held":
            self.stats["held_for_people"] += 1

    def _definition_hold(self, signal: dict) -> list[str]:
        if _target_kind(signal) != TARGET_KIND_MEMORY:
            return []
        if self.definitions_unreadable:
            return [DEFINITIONS_UNREADABLE]
        return self._defined_terms_of(signal)

    def _bring_definition_hold(
        self, proposal_id: str, signal: dict, hold: list[str], *, conn: Any
    ) -> Callable[[], None] | None:
        if not hold:
            return None
        proposal = self.proposals.lock(proposal_id, conn=conn) or {}
        payload = proposal.get("payload") or {}
        held = payload.get(DEFINED_TERMS_KEY) or []
        combined = sorted({*held, *hold})
        if combined != held:
            self.proposals.set_payload_value(proposal_id, DEFINED_TERMS_KEY, combined, conn=conn)
            named = ", ".join(hold)
            reason = f"{payload.get('reason') or ''} Touches agreed definitions ({named}), so a person decides."
            self.proposals.set_payload_value(proposal_id, "reason", reason.strip(), conn=conn)
            if proposal.get("action") == "create":
                domain_ids = self._without_everyone(list(payload.get("domain_ids") or []))
                self.proposals.set_payload_value(proposal_id, "domain_ids", domain_ids, conn=conn)
        offered = payload.get(OWNER_OFFERED_KEY) or []
        offerable = not self.definitions_unreadable and proposal.get("action") in AUTO_ACTIONS
        if not offerable or not set(hold) - set(offered):
            return None
        joined = fallback_decision(signal, "")
        title = str(payload.get("title") or joined.title)
        statement = str(payload.get("statement") or joined.statement)
        terms = sorted({*offered, *hold})
        decision = replace(joined, title=title, statement=statement)
        return lambda: self._offer_to_metric_owner(decision, signal, proposal_id, terms)

    def _note_author_outside_groups(self, proposal_id: str) -> None:
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        payload = proposal.get("payload") or {}
        if payload.get(OUTSIDE_LISTED_GROUPS_KEY) or str(payload.get("scope") or ALL) != ALL:
            return
        if not self.proposals.set_payload_value(proposal_id, OUTSIDE_LISTED_GROUPS_KEY, True):
            return
        self.proposals.set_payload_value(
            proposal_id, "reason", f"{payload.get('reason') or ''} {OUTSIDE_LISTED_REASON}".strip()
        )
        self.stats["outside_listed_groups"] += 1

    def _mark_team_evidence(self, proposal_id: str, signal: dict, author: AuthorScope) -> None:
        if not author.team_hint:
            return
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        payload = proposal.get("payload") or {}
        if str(payload.get("scope") or ALL) != ALL:
            return
        marked = [list(pair) for pair in payload.get(TEAM_EVIDENCE_KEY) or []]
        pair = [str(signal.get("source") or ""), str(signal.get("thread_id") or "")]
        if pair not in marked:
            self.proposals.set_payload_value(proposal_id, TEAM_EVIDENCE_KEY, [*marked, pair])

    def _hold_outside_team(self, proposal_id: str, signal: dict) -> None:
        if not self.team_hint_scope or _target_kind(signal) != TARGET_KIND_MEMORY:
            return
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        payload = proposal.get("payload") or {}
        team = payload.get(TEAM_HINT_GROUP_KEY)
        if not isinstance(team, dict) or payload.get(SCOPE_HELD_KEY):
            return
        if str(payload.get("scope") or ALL) != f"group:{team.get('id')}":
            return
        if team.get("id") in {self.group_ids.get(name) for name in self._groups_of(signal.get("user_id"))}:
            return
        self.proposals.set_payload_value(proposal_id, SCOPE_HELD_KEY, True)
        reason = f"{payload.get('reason') or ''} {outside_team_reason(str(team.get('name') or ''))}"
        self.proposals.set_payload_value(proposal_id, "reason", reason.strip())

    def _attach(self, proposal_id: str, signal: dict) -> bool:
        author = self._author_scope(signal)
        hold = self._definition_hold(signal)
        evidence = [_evidence(signal)]
        try:
            with memory_items_repo().transaction() as conn:
                self.proposals.lock_live_evidence(evidence, conn=conn)
                if author.held_reason and not author.team_hint:
                    self.proposals.set_payload_value(proposal_id, SCOPE_HELD_KEY, True, conn=conn)
                offer = self._bring_definition_hold(proposal_id, signal, hold, conn=conn)
                _added, gave_way = add_evidence_in(proposal_id, evidence, conn=conn)
        except ValueError as exc:
            if str(exc) != PROPOSAL_NOT_OPEN:
                raise
            return False
        announce_gave_way(proposal_id, gave_way)
        if offer is not None:
            offer()
        if author.outside_listed:
            self._note_author_outside_groups(proposal_id)
        self._hold_outside_team(proposal_id, signal)
        self._mark_team_evidence(proposal_id, signal, author)
        self.stats["attached"] += 1
        self._touch(proposal_id)
        self._after_write(proposal_id)
        return True

    def _defined_terms_of(self, signal: dict) -> list[str]:
        if _target_kind(signal) != TARGET_KIND_MEMORY:
            return []
        return defined_terms_named(signal.get("entities") or [], self.defined_terms)

    def _without_everyone(self, domain_ids: list[str]) -> list[str]:
        everyone = {d["id"] for d in self.domains if EVERYONE in d["readers"]}
        return [domain_id for domain_id in domain_ids if domain_id not in everyone]

    def _offer_to_metric_owner(self, decision: Decision, signal: dict, proposal_id: str, terms: list[str]) -> None:
        gap_signal = {**signal, "signal_kind": SOURCE_GAP}
        statement = normalise(decision.statement)
        reader = MemoryReader.organisation()
        if self.proposals.open_proposal_with_statement(statement, target_kind=TARGET_KIND_SOURCE_GAP, reader=reader):
            return
        touched = self._last_touched
        self._write(_fix_gap(decision, gap_signal), gap_signal)
        if self._last_touched is not None and self._last_touched != touched:
            self.proposals.set_payload_value(self._last_touched, OFFERED_FOR_KEY, proposal_id)
        self._last_touched = touched
        self.proposals.set_payload_value(proposal_id, OWNER_OFFERED_KEY, terms)

    def _reaches_everyone(self, group_id: str) -> bool:
        if group_id not in self.universal_groups:
            if self.active_people is None:
                self.active_people = frozenset(
                    str(u["id"])
                    for u in users_repo().list_all()
                    if u.get("active") is not False and u.get("kind", HUMAN_KIND) == HUMAN_KIND
                )
            members = user_group_members_repo().list_active_member_ids_by_group([group_id]).get(group_id, [])
            self.universal_groups[group_id] = bool(self.active_people) and self.active_people <= set(members)
        return self.universal_groups[group_id]

    def _team_groups_of(self, user_id: str | None) -> dict[str, str]:
        named = {name: self.group_ids[name] for name in self._groups_of(user_id) if name in self.group_ids}
        return {name: group_id for name, group_id in named.items() if not self._reaches_everyone(group_id)}

    def _team_hinted(self, signal: dict) -> bool:
        return self.team_hint_scope and signal.get("audience_hint") == TEAM_HINT

    def _scoped(self, signal: dict) -> bool:
        return _target_kind(signal) == TARGET_KIND_MEMORY and (
            self.knowledge_groups is not None or self._team_hinted(signal)
        )

    def _author_scope(self, signal: dict) -> AuthorScope:
        if not self._scoped(signal):
            return AuthorScope()
        if self.knowledge_groups is not None:
            return author_scope(self._groups_of(signal.get("user_id")), self.knowledge_groups)
        return team_scope(self._team_groups_of(signal.get("user_id")))

    def _placement_scope(self, signal: dict) -> str | None:
        hint = signal.get("audience_hint")
        if hint in (None, ORG_WIDE_HINT):
            return self._author_scope(signal).scope
        user_id = signal.get("user_id")
        own = f"user:{user_id}" if user_id else None
        if hint != TEAM_HINT:
            return own
        team = team_scope(self._team_groups_of(user_id))
        return own if team.held_reason else team.scope

    def _receivable(self, signal: dict, *, any_choice: bool = True) -> Callable[[Candidate], bool] | None:
        if not self._scoped(signal):
            return None
        author = self._author_scope(signal)
        scopes = author.matching_scopes() if any_choice else (ALL, author.scope)
        groups = set(self._groups_of(signal.get("user_id")))
        readable = {d["id"] for d in self.domains if EVERYONE in d["readers"] or groups & set(d["readers"])}

        def in_scope(candidate: Candidate) -> bool:
            return candidate.scope in scopes or candidate.scope == self._picked_scope(author, candidate.domain_ids)

        return lambda candidate: (
            in_scope(candidate) and (not candidate.domain_ids or bool(readable & set(candidate.domain_ids)))
        )

    def _picked_scope(self, author: AuthorScope, domain_ids: tuple[str, ...]) -> str | None:
        if len(domain_ids) != 1 or not author.choices:
            return None
        readers = next((set(d["readers"]) for d in self.domains if d["id"] == domain_ids[0]), set())
        fitting = [group_id for group_id, name in author.choices if name in readers]
        return f"group:{fitting[0]}" if len(fitting) == 1 else None

    def _matching_scopes(self, signal: dict) -> tuple[str, ...] | None:
        if not self._scoped(signal):
            return None
        return self._author_scope(signal).matching_scopes()

    def _offered_to(self, author: AuthorScope) -> list[dict[str, Any]]:
        if author.group is None:
            return self.domains
        return [d for d in self.domains if author.group in d["readers"] or EVERYONE in d["readers"]]

    def _scope_held_reason(self, decision: Decision, author: AuthorScope) -> str:
        if author.team_hint:
            return author.held_reason if _target_scope(decision) is None else ""
        if author.held_reason:
            return author.held_reason
        if author.group and _target_scope(decision) == ALL:
            return f"An author in {author.group} would change knowledge everyone receives, so a person decides."
        return ""

    def _reach_scope(self, scope: str, domain_ids: list[str], decision: Decision, signal: dict) -> str:
        if not self.reach_everyone or _target_kind(signal) != TARGET_KIND_MEMORY:
            return scope
        return widened_scope_for(scope, domain_ids, (decision.title, decision.statement), self.sensitive_domains)

    def _write(self, decision: Decision, signal: dict, reopen: dict[str, str] | None = None) -> None:
        decision = _report_fallback(decision, signal, self.index)
        defined_terms = self._defined_terms_of(signal)
        author = self._author_scope(signal)
        domain_ids = _domain_ids(decision, signal)
        if defined_terms and decision.action == "create":
            domain_ids = self._without_everyone(domain_ids)
        payload = {
            "title": decision.title,
            "statement": decision.statement,
            "entities": _entities(signal),
            "scope": self._reach_scope(_proposed_scope(decision, author), domain_ids, decision, signal),
            "audience_hint": signal.get("audience_hint"),
            "domain_ids": domain_ids,
            "conflict_item_ids": list(decision.conflict_item_ids),
            "reason": decision.reason,
            "statement_kind": decision.statement_kind,
            CONFLICT_AWARE_KEY: True,
        }
        if _target_kind(signal) == TARGET_KIND_SOURCE_GAP:
            payload.update(_gap_route(decision.statement_kind, payload["entities"]))
        hold = self._definition_hold(signal)
        if hold:
            payload[DEFINED_TERMS_KEY] = hold
            named = ", ".join(hold)
            payload["reason"] = (
                f"{payload['reason']} Touches agreed definitions ({named}), so a person decides.".strip()
            )
        held_reason = self._scope_held_reason(decision, author)
        if held_reason:
            payload[SCOPE_HELD_KEY] = True
            payload["reason"] = f"{payload['reason']} {held_reason}".strip()
        if held_reason and author.choices:
            payload[TEAM_HINT_CHOICES_KEY] = [{"id": group_id, "name": name} for group_id, name in author.choices]
        if author.team_hint and author.group and payload["scope"] == author.scope:
            payload[TEAM_HINT_GROUP_KEY] = {"id": author.scope.removeprefix("group:"), "name": author.group}
            payload["reason"] = f"{payload['reason']} {team_scope_reason(author.group)}".strip()
        if author.outside_listed and decision.action == "create":
            payload[OUTSIDE_LISTED_GROUPS_KEY] = True
            payload["reason"] = f"{payload['reason']} {OUTSIDE_LISTED_REASON}".strip()
            self.stats["outside_listed_groups"] += 1
        if signal.get("approved_upstream"):
            payload["approved_upstream"] = True
        statement_author = authored_by(signal, decision.statement)
        if statement_author is not None and (decision.action in OWNER_ACTIONS or decision.conflict_item_ids):
            payload[STATEMENT_AUTHOR_KEY] = statement_author
        if reopen is not None:
            payload[REOPENS_PROPOSAL_KEY] = reopen["proposal_id"]
            payload["reason"] = f"{reopen['reason']} {payload['reason']}".strip()
        findings = [f.to_dict() for f in scan_for_agent_directives(decision.statement)] if decision.statement else []
        target_kind = _target_kind(signal)
        proposal = self.proposals.create(
            action=decision.action,
            subject=redact_contact_details(signal.get("subject") or decision.title),
            payload=payload,
            target_id=decision.target_id,
            created_by=IMPROVEMENT_AGENT_ACTOR,
            directive_findings=findings,
            evidence=[_evidence(signal)],
            target_kind=target_kind,
        )
        if reopen is not None:
            self.reopened.add(reopen["proposal_id"])
            self.stats["reopened_rejected"] += 1
        self._touch(proposal["id"])
        if decision.fallback:
            self.stats["fallbacks"] += 1
        if target_kind == TARGET_KIND_SOURCE_GAP:
            self.stats["source_gaps"] += 1
            return
        self.index.add(
            Candidate(
                "proposal", proposal["id"], decision.title, decision.statement, tuple(domain_ids), payload["scope"]
            )
        )
        self.stats["created"] += 1
        self._after_write(proposal["id"])
        if defined_terms and decision.action in AUTO_ACTIONS:
            self._offer_to_metric_owner(decision, signal, proposal["id"], defined_terms)

    def _states_a_rule(self, proposal_id: str) -> bool:
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        payload = proposal.get("payload") or {}
        return (
            proposal.get("action") in RULE_ACTIONS
            and bool(str(payload.get("statement") or "").strip())
            and payload.get("statement_kind") == STATEMENT_RULE
        )

    def _write_unless_finding(self, decision: Decision, signal: dict, reopen: dict[str, str] | None) -> None:
        if decision.statement_kind != STATEMENT_FINDING:
            self._write(decision, signal, reopen)
        elif _target_kind(signal) == TARGET_KIND_SOURCE_GAP:
            self._write(_fix_gap(decision, signal), signal, reopen)
        else:
            self.stats["held_findings"] += 1

    def _in_owner_words(self, decision: Decision, signal: dict) -> Decision:
        if not owner_words(signal.get("origin"), signal.get("source")):
            return decision
        statement = within_ceiling(redact_contact_details(collapse(signal.get("statement"), MAX_STATEMENT_CHARS)))
        author = authored_by(signal, statement)
        if author is None or decision.fallback:
            return decision
        if decision.statement_kind != STATEMENT_RULE:
            return decision
        candidate = {
            "action": decision.action,
            "target_id": decision.target_id,
            "target_kind": _target_kind(signal),
            "payload": {
                "domain_ids": _domain_ids(decision, signal),
                "audience_hint": signal.get("audience_hint"),
                "scope": _proposed_scope(decision, self._author_scope(signal)),
                "conflict_item_ids": list(decision.conflict_item_ids),
            },
        }
        if decision.action != RESOLVE_CONFLICT and not is_owner_update(candidate):
            return decision
        return replace(decision, statement=statement) if could_settle(author["user_id"], candidate) else decision

    def _withholds_owner_path(self, proposal_id: str, signal: dict) -> bool:
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        if not on_owner_path(proposal):
            return False
        if is_owner_update(proposal) and not owner_words(signal.get("origin"), signal.get("source")):
            return False
        author = authored_by(signal, (proposal.get("payload") or {}).get("statement"))
        if author is None or author["user_id"] == statement_author(proposal):
            return False
        return could_settle(author["user_id"], proposal)

    def _is_fix_gap(self, proposal_id: str) -> bool:
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        payload = proposal.get("payload") or {}
        return (
            proposal.get("target_kind") == TARGET_KIND_SOURCE_GAP
            and gap_kind(payload) == GAP_FIX
            and bool(str(payload.get("statement") or "").strip())
        )

    def _rejected_match(
        self,
        kind: str,
        query: str,
        ranked: list[tuple[Candidate, float]],
        ranked_embedded: bool,
        admits: Callable[[Candidate], bool] | None = None,
    ) -> tuple[Candidate, float] | None:
        match = self.rejected[kind].same_lesson(query, admits=admits)
        if match is None or match[0].id in self.reopened:
            return None
        candidate, score, embedded = match
        if embedded == ranked_embedded and ranked and ranked[0][1] > score:
            return None
        return candidate, score

    def _reopening(self, proposal_id: str, new_users: int, deliberate: bool) -> dict[str, str]:
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        decided = proposal.get("decided_at")
        when = f" on {decided.date().isoformat()}" if decided else ""
        why = (
            "suggested again on purpose" if deliberate else f"taught again by {new_users} other people in conversations"
        )
        reason = f"Reopens rejected proposal {proposal_id}: {why} after it was rejected{when}."
        note = redact_contact_details(collapse(proposal.get("decision_note"), 300))
        if note:
            reason = f"{reason} Rejection note: {note}"
        return {"proposal_id": proposal_id, "reason": reason}

    def handle(self, signal: dict, handled: set[tuple[str, str]]) -> str | None:
        self._last_touched = None
        norm = normalise(signal.get("statement") or "")
        key = (_target_kind(signal), norm)
        sortable = self._sortable(signal)
        if (signal.get("signal_kind") in SKIPPED_KINDS and not sortable) or not norm or key in handled:
            self.stats["skipped"] += 1
            return None
        if belongs_to_semantic_layer(signal, self.semantic_coverage):
            if sortable:
                taken, touched = self._place(signal, handled, access_only=True)
                if taken:
                    return touched
            return self._semantic_layer_gap(signal, handled, key)
        if sortable:
            taken, touched = self._place(signal, handled)
            if taken:
                return touched
            if signal.get("signal_kind") in SKIPPED_KINDS:
                self.stats["skipped"] += 1
                return None
        existing = self.proposals.open_proposal_with_statement(
            norm,
            target_kind=_target_kind(signal),
            target_id=_reported_item(signal),
            scopes=self._matching_scopes(signal),
            reader=MemoryReader.organisation(),
        )
        if (
            existing is not None
            and signal.get("signal_kind") == SOURCE_GAP
            and not (self._states_a_rule(existing) or self._is_fix_gap(existing))
        ):
            existing = None
        if existing is not None and self._withholds_owner_path(existing, signal):
            existing = None
        if existing is not None and self._attach(existing, signal):
            handled.add(key)
            return self._last_touched
        query = f"{signal.get('subject')}. {signal.get('statement')}"
        admits = self._receivable(signal)
        ranked, ranked_embedded = self.index.rank_scored(query, admits=admits)
        reopen = None
        rivals = ranked if key[0] == TARGET_KIND_MEMORY else []
        own_scope = self._receivable(signal, any_choice=False)
        rejected = self._rejected_match(key[0], query, rivals, ranked_embedded, own_scope)
        if rejected is not None:
            candidate, score = rejected
            deliberate = signal.get("confirmed_by_user") is True or bool(signal.get("approved_upstream"))
            new_users = self.proposals.record_reteaching(
                candidate.id, _evidence(signal), reopen_at=0 if deliberate else REOPEN_MIN_NEW_USERS
            )
            if new_users is not None and new_users < REOPEN_MIN_NEW_USERS and not deliberate:
                logger.info(
                    "memory-improvement: signal %s/%s#%s not proposed: %s:%s (score %.2f)",
                    signal.get("source"),
                    signal.get("thread_id"),
                    signal.get("signal_ordinal"),
                    MATCHES_REJECTED,
                    candidate.id,
                    score,
                )
                self.stats["matched_rejected"] += 1
                self._last_touched = candidate.id
                handled.add(key)
                return candidate.id
            if new_users is not None:
                reopen = self._reopening(candidate.id, new_users, deliberate)
        decision = self._decide(signal, _with_reported_item(ranked, signal, self.index))
        signal = _as_contradiction(decision, signal)
        decision = self._in_owner_words(decision, signal)
        if decision.statement_kind == STATEMENT_FINDING:
            self._write_unless_finding(decision, signal, reopen)
        elif decision.action == "attach" and self._joins_open_conflict(decision.target_id, signal):
            pass
        elif decision.action == "no_change" or (
            decision.action == "attach" and _target_kind(signal) != TARGET_KIND_MEMORY
        ):
            self.stats["no_change"] += 1
        elif self._same_as_item(decision):
            self.stats["same_as_item"] += 1
        elif decision.action == "attach" and decision.target_id:
            if not self._attach(decision.target_id, signal):
                self._write_unless_finding(fallback_decision(signal, "attach target closed"), signal, reopen)
        elif self._joined_conflict(decision, signal, reopen):
            pass
        elif not self._combined(decision, signal, ranked, reopen):
            self._write(decision, signal, reopen)
        handled.add(key)
        return self._last_touched

    def _sortable(self, signal: dict) -> bool:
        return (
            self.autopilot
            and signal.get("origin") == ORIGIN_SESSION_ANALYSIS
            and signal.get("signal_kind") in SORTED_KINDS
            and not signal.get(SORTED_KEY)
        )

    def _place(
        self, signal: dict, handled: set[tuple[str, str]], *, access_only: bool = False
    ) -> tuple[bool, str | None]:
        key = (_target_kind(signal), normalise(signal.get("statement") or ""))
        signal_id = str(signal["id"])
        try:
            stored = memory_signal_placements_repo().placed([signal_id]).get(signal_id)
            placement = None if stored is not None else self._sort(signal)
        except (_Stop, *ACCOUNT_LEVEL_LLM_ERRORS):
            raise
        except Exception:
            logger.exception("memory-improvement: sorting signal %s failed; it takes the usual path", signal_id)
            return False, None
        if access_only and not access_brief(stored, placement):
            return False, None
        if stored is not None:
            self.stats["already_placed"] += 1
            place = str(stored.get("place") or "")
            states_rule = place == "brief" and bool(stored.get("states_rule"))
            touched = stored.get("proposal_id") if place == "brief" else None
            if place == "question" and not _asks(signal):
                return False, None
            if place == "question":
                join_question(self, signal)
        elif placement is not None:
            self.stats["signals"] += 1
            taken, touched = self._route(signal, placement)
            if not taken:
                return False, None
            states_rule = placement.place == "brief" and placement.states_rule
            if placement.place == "question" and not _asks(signal):
                return False, None
        else:
            return False, None
        if states_rule:
            self.handle({**signal, "signal_kind": RULE_KIND, SORTED_KEY: True}, handled)
        handled.add(key)
        self._last_touched = touched
        return True, touched

    def _sort(self, signal: dict) -> Placement | None:
        remaining = self.deadline - time.monotonic()
        if remaining < MIN_CALL_SECONDS:
            raise _Stop
        try:
            return sort_remark(self.extractor, signal, self.tables, timeout_s=remaining)
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise _Stop from exc
        except ACCOUNT_LEVEL_LLM_ERRORS:
            raise
        except Exception:
            logger.exception("memory-improvement: the sort call for signal %s failed", signal.get("id"))
            return None

    def _store(self, signal: dict, placement: Placement, proposal_id: str | None = None) -> None:
        memory_signal_placements_repo().place(
            str(signal["id"]),
            place=placement.place,
            subject_kind=placement.subject_kind,
            subject=placement.subject,
            scope=self._placement_scope(signal),
            states_rule=placement.states_rule,
            reason=placement.reason,
            proposal_id=proposal_id,
        )

    def _route(self, signal: dict, placement: Placement) -> tuple[bool, str | None]:
        touched: str | None = None
        if placement.place == "brief":
            touched = join_brief(self, signal, placement)
        elif placement.place == "data_request":
            outcome, request_id = file_found_report(signal, placement.subject or str(signal.get("subject") or ""))
            if outcome not in FILED_OUTCOMES:
                logger.info(
                    "memory-improvement: signal %s asks for data; no Data Request was filed (%s)", signal["id"], outcome
                )
                return False, None
            self._store(signal, placement, request_id)
        else:
            self._store(signal, placement)
            if placement.place == "question" and _asks(signal):
                join_question(self, signal)
        self.stats[f"placed_{placement.place}"] += 1
        return True, touched

    def _same_as_item(self, decision: Decision) -> bool:
        return same_as_item(decision.action, decision.target_id, decision.statement)

    def _joined_conflict(self, decision: Decision, signal: dict, reopen: dict[str, str] | None) -> bool:
        if (
            reopen is not None
            or decision.action != RESOLVE_CONFLICT
            or decision.fallback
            or not decision.target_id
            or not decision.statement
            or _target_kind(signal) != TARGET_KIND_MEMORY
        ):
            return False
        domain_ids = set(_domain_ids(decision, signal))
        scope = _proposed_scope(decision, self._author_scope(signal))
        organisation = MemoryReader.organisation()
        disputed = disputed_item_ids(decision.target_id, decision.conflict_item_ids)
        for proposal_id in open_conflict_ids(disputed):
            proposal = self.proposals.get(proposal_id, reader=organisation) or {}
            payload = proposal.get("payload") or {}
            if (
                set(payload.get("domain_ids") or []) != domain_ids
                or str(payload.get("scope") or ALL) != scope
                or payload.get("admin_only") is True
                or payload.get("approved_upstream")
                or (self.autopilot and not is_held(proposal))
                or self._withholds_owner_path(proposal_id, signal)
            ):
                continue
            if not covers(proposal, disputed):
                continue
            known = {e.get("user_id") for e in proposal.get("evidence") or [] if e.get("user_id")}
            if not self._attach(proposal_id, signal):
                continue
            if (
                signal.get("user_id") not in known
                and shareable([_evidence(signal)])
                and note_version(proposal_id, decision.statement, signal.get("user_id"))
            ):
                self.stats["conflict_versions"] += 1
            self.stats["joined_conflicts"] += 1
            return True
        return False

    def _joins_open_conflict(self, proposal_id: str | None, signal: dict) -> bool:
        if not proposal_id or _target_kind(signal) == TARGET_KIND_MEMORY:
            return False
        proposal = self.proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        if proposal.get("status") not in OPEN_STATUSES or not is_conflict(proposal):
            return False
        if not self._attach(proposal_id, {**signal, ROUTED_AS_MEMORY_KEY: True}):
            return False
        self.stats["joined_conflicts"] += 1
        return True

    def _combine_candidates(
        self, ranked: list[tuple[Candidate, float]], domain_ids: list[str], scope: str
    ) -> list[dict]:
        found: list[dict] = []
        for candidate, _ in ranked:
            if candidate.kind != "proposal" or set(candidate.domain_ids) != set(domain_ids):
                continue
            proposal = self.proposals.get(candidate.id, reader=MemoryReader.organisation())
            if proposal is not None and combinable(proposal, domain_ids=domain_ids, scope=scope):
                found.append(proposal)
            if len(found) == MAX_COMBINE_CANDIDATES:
                break
        return found

    def _combined(
        self, decision: Decision, signal: dict, ranked: list[tuple[Candidate, float]], reopen: dict[str, str] | None
    ) -> bool:
        if (
            reopen is not None
            or decision.action != COMBINABLE_ACTION
            or decision.fallback
            or decision.statement_kind != STATEMENT_RULE
            or _target_kind(signal) != TARGET_KIND_MEMORY
            or signal.get("approved_upstream")
            or self._defined_terms_of(signal)
            or self._author_scope(signal).held_reason
        ):
            return False
        domain_ids = _domain_ids(decision, signal)
        scope = _proposed_scope(decision, self._author_scope(signal))
        candidates = self._combine_candidates(ranked, domain_ids, scope) if domain_ids else []
        remaining = self.deadline - time.monotonic()
        if not candidates or remaining < MIN_CALL_SECONDS:
            return False
        try:
            combination = judge_combination(
                self.extractor,
                title=decision.title,
                statement=decision.statement,
                candidates=candidates,
                subject_id=_subject_id(signal),
                timeout_s=remaining,
            )
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise _Stop from exc
        if combination is None:
            return False
        target = next(p for p in candidates if p["id"] == combination.proposal_id)
        combined = combine_into(
            combination.proposal_id,
            statement=combination.statement,
            title=combination.title,
            expected_statement=str((target.get("payload") or {}).get("statement") or ""),
            domain_ids=domain_ids,
            scope=scope,
            reason=f"Combined with a related signal: {combination.reason}".strip(),
            entities=_entities(signal),
            audience_hint=signal.get("audience_hint"),
            evidence=[_evidence(signal)],
        )
        if not combined:
            return False
        self.stats["combined"] += 1
        self._touch(combination.proposal_id)
        self.index.replace(
            Candidate(
                "proposal", combination.proposal_id, combination.title, combination.statement, tuple(domain_ids), scope
            )
        )
        self._after_write(combination.proposal_id)
        return True

    def _decide(self, signal: dict, ranked: list[tuple[Candidate, float]]) -> Decision:
        remaining = self.deadline - time.monotonic()
        if remaining < MIN_CALL_SECONDS:
            raise _Stop
        try:
            defined_terms = self._defined_terms_of(signal)
            decision = decide_signal(
                {**signal, "author_groups": self._groups_of(signal.get("user_id")), "defined_terms": defined_terms},
                ranked,
                self._offered_to(self._author_scope(signal)),
                self.extractor,
                policy=(
                    with_defined_term_rule(self.policy, with_domains=not self.autopilot)
                    if defined_terms
                    else self.policy
                ),
                timeout_s=remaining,
                with_domains=not self.autopilot,
            )
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise _Stop from exc
        self.stats["signals"] += 1
        return decision

    def _semantic_layer_gap(self, signal: dict, handled: set[tuple[str, str]], key: tuple[str, str]) -> str | None:
        decision = self._decide(signal, [])
        if decision.statement_kind == STATEMENT_FINDING:
            self._write(_fix_gap(decision, signal), signal)
        else:
            self.stats["held_source_gaps"] += 1
        handled.add(key)
        return self._last_touched

    def snapshot(self) -> dict:
        return {**self.stats, "uses_embeddings": self.index.uses_embeddings, "proposal_ids": list(self.touched)}

    def _conversation(self, signals_repo, conversation: dict, signals: list[dict]) -> bool:
        with signals_repo.conversation_claim(
            source=conversation["source"], thread_id=conversation["thread_id"]
        ) as held:
            current = (
                signals_repo.unconsumed_conversation(
                    source=conversation["source"],
                    thread_id=conversation["thread_id"],
                    prompt_version=SIGNALS_PROMPT_VERSION,
                    reader=MemoryReader.organisation(),
                )
                if held
                else None
            )
            if current is None or current["updated_at"] != conversation["updated_at"]:
                self.stats["claimed_elsewhere"] = self.stats.get("claimed_elsewhere", 0) + 1
                return False
            return self._claimed_conversation(signals_repo, conversation, signals)

    def _claimed_conversation(self, signals_repo, conversation: dict, signals: list[dict]) -> bool:
        source, thread_id = conversation["source"], conversation["thread_id"]
        proposal_ids: dict[str, str | None] = {}
        try:
            handled = {
                (kind, norm)
                for kind in (TARGET_KIND_MEMORY, TARGET_KIND_SOURCE_GAP)
                for norm in self.proposals.handled_statements(
                    source=source,
                    thread_id=thread_id,
                    include_unconfirmed=False,
                    target_kind=kind,
                    reader=MemoryReader.organisation(),
                )
            }
            for signal in signals:
                proposal_ids[signal["id"]] = self.handle(
                    {**signal, "conversation_end": conversation["conversation_end"]}, handled
                )
        except (_Stop, *ACCOUNT_LEVEL_LLM_ERRORS):
            raise
        except Exception:
            logger.exception("memory-improvement: conversation %s/%s failed; deferred", source, thread_id)
            self.stats["failed_conversations"] += 1
            signals_repo.defer(source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION)
            return False
        consumed = signals_repo.mark_consumed(
            source=source,
            thread_id=thread_id,
            prompt_version=SIGNALS_PROMPT_VERSION,
            updated_at=conversation["updated_at"],
            proposal_ids=proposal_ids,
        )
        self.stats["conversations"] += 1
        return consumed

    def drain_direct(self, signals_repo, max_signals: int) -> None:
        failed: list[dict] = []
        try:
            self._drain_direct(signals_repo, max_signals, failed)
        finally:
            self._release(signals_repo, failed, refund=False)

    def _drain_direct(self, signals_repo, max_signals: int, failed: list[dict]) -> None:
        budget = max_signals
        while budget > 0:
            claimed = signals_repo.claim_direct(
                limit=min(budget, CONVERSATION_PAGE_SIZE),
                lease_seconds=DIRECT_LEASE_SECONDS,
                max_attempts=DIRECT_MAX_ATTEMPTS,
            )
            if not claimed:
                return
            for index, signal in enumerate(claimed):
                if time.monotonic() >= self.deadline:
                    self.stats["stopped_early"] = True
                    self._release(signals_repo, claimed[index:], refund=True)
                    return
                try:
                    proposal_id = self.handle({**signal, DIRECT_SIGNAL_KEY: signal["id"]}, set())
                except ValueError as exc:
                    if str(exc) not in (PROMOTION_WITHDRAWN, SIGNAL_WITHDRAWN):
                        logger.exception(
                            "memory-improvement: direct signal %s failed; it will be released at the end of the run",
                            signal["id"],
                        )
                        failed.append(signal)
                        continue
                    proposal_id = None
                except _Stop:
                    self.stats["stopped_early"] = True
                    self._release(signals_repo, claimed[index:], refund=True)
                    return
                except ACCOUNT_LEVEL_LLM_ERRORS:
                    self._release(signals_repo, claimed[index:], refund=True)
                    raise
                except Exception:
                    logger.exception(
                        "memory-improvement: direct signal %s failed; it will be released at the end of the run",
                        signal["id"],
                    )
                    failed.append(signal)
                    continue
                if not signals_repo.mark_direct_consumed(
                    signal["id"], claimed_until=signal["claimed_until"], proposal_id=proposal_id
                ):
                    logger.warning(
                        "memory-improvement: direct signal %s was claimed by another run; not counted", signal["id"]
                    )
                    continue
                self.stats["direct_signals"] += 1
                budget -= 1

    def _release(self, signals_repo, signals: list[dict], *, refund: bool) -> None:
        for signal in signals:
            attempts = signals_repo.release_direct(signal["id"], claimed_until=signal["claimed_until"], refund=refund)
            if not refund and attempts is not None and attempts >= DIRECT_MAX_ATTEMPTS:
                logger.warning("memory-improvement: direct signal %s gave up after %s attempts", signal["id"], attempts)
                self.stats["direct_exhausted"] += 1

    def drain(self, signals_repo, max_signals: int) -> None:
        budget = max_signals
        attempted: set[tuple[str, str]] = set()
        left_unconsumed = 0
        while budget > 0:
            page = signals_repo.unconsumed_conversations(
                prompt_version=SIGNALS_PROMPT_VERSION,
                limit=CONVERSATION_PAGE_SIZE + left_unconsumed,
                reader=MemoryReader.organisation(),
            )
            fresh = [c for c in page if (c["source"], c["thread_id"]) not in attempted]
            if not fresh:
                return
            for conversation in fresh:
                if time.monotonic() >= self.deadline:
                    self.stats["stopped_early"] = True
                    return
                signals = signals_repo.signals_for_conversation(
                    source=conversation["source"],
                    thread_id=conversation["thread_id"],
                    prompt_version=SIGNALS_PROMPT_VERSION,
                    reader=MemoryReader.organisation(),
                )
                if len(signals) > budget and budget < max_signals:
                    return
                attempted.add((conversation["source"], conversation["thread_id"]))
                decided_before = self.stats["signals"]
                try:
                    consumed = self._conversation(signals_repo, conversation, signals)
                except _Stop:
                    self.stats["stopped_early"] = True
                    return
                if not consumed:
                    left_unconsumed += 1
                budget -= self.stats["signals"] - decided_before
                if budget <= 0:
                    return


def _propose_step(result: dict, *args: Any, **kwargs: Any) -> Step:
    proposal_ids = [str(i) for i in result.get("proposal_ids") or []]
    return Step(
        decision="proposed" if proposal_ids else "none",
        subject_ids=[str(kwargs.get("thread_id") or ""), *proposal_ids],
        counts={k: v for k, v in result.items() if k in ("conversations", "signals") and isinstance(v, int)},
    )


@brain_step("propose", _propose_step)
def improve_conversation(
    extractor,
    *,
    source: str,
    thread_id: str,
    deadline: float,
    policy: str | None = None,
    embed=None,
) -> dict:
    repo = memory_signals_repo()
    reader = MemoryReader.organisation()
    conversation = repo.unconsumed_conversation(
        source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION, reader=reader
    )
    if conversation is None:
        return {"conversations": 0, "signals": 0, "proposal_ids": []}
    signals = repo.signals_for_conversation(
        source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION, reader=reader
    )
    run = _Run(extractor, deadline=deadline, policy=policy, embed=embed)
    try:
        run._conversation(repo, conversation, signals)
    except _Stop:
        run.stats["stopped_early"] = True
    settle_promotions_quietly()
    return run.snapshot()


def run_improvement(
    extractor,
    *,
    deadline: float,
    max_signals: int = MAX_SIGNALS_PER_RUN,
    policy: str | None = None,
    embed=None,
    direct_only: bool = False,
    backlog_only: bool = False,
) -> dict:
    run = _Run(extractor, deadline=deadline, policy=policy, embed=embed)
    repo = memory_signals_repo()
    backlog: dict[str, int] | None = None
    try:
        if not backlog_only:
            run.drain_direct(repo, max_signals)
        if not direct_only and not backlog_only and not run.stats["stopped_early"]:
            run.drain(repo, max_signals)
        if run.autopilot and not direct_only and not run.stats["stopped_early"]:
            if backlog_only:
                run.deadline = time.monotonic() + BACKLOG_ONLY_SECONDS
            backlog = regroup_backlog(run, budget_s=run.deadline - time.monotonic())
    except ACCOUNT_LEVEL_LLM_ERRORS:
        logger.warning("memory-improvement: stopped by an account-level model error after %s", run.snapshot())
        raise
    stats = run.snapshot()
    if backlog is not None:
        stats["backlog"] = backlog
    from src.corporate_memory.agent_capture import route_pending_agents

    stats["personal_notes_routed"] = route_pending_personal()["written"]
    stats["agent_lessons_routed"] = route_pending_agents()["written"]
    settle_promotions_quietly()
    logger.info("memory-improvement: %s", stats)
    return stats
