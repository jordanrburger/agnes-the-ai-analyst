from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from app.worker.kinds_session_data_requests import FILED_OUTCOMES, file_found_report
from connectors.llm.exceptions import LLMRateLimitError, LLMTimeoutError
from src.corporate_memory.briefs import BRIEF_KIND, BRIEF_SUBJECT, BriefText, routed, write_brief
from src.corporate_memory.briefs_consolidate import (
    CONSOLIDATE_ATTEMPTS,
    CONSOLIDATED,
    MAX_CONSOLIDATE_BRIEFS,
    BriefGroup,
    consolidate_briefs,
    consolidated,
)
from src.corporate_memory.improvement_decision import ACCOUNT_LEVEL_LLM_ERRORS
from src.corporate_memory.improvement_prompt import STATEMENT_FINDING
from src.corporate_memory.policy import IMPROVEMENT_AGENT_ACTOR
from src.corporate_memory.question_join import join_question, question_groups
from src.corporate_memory.remark_sort import Placement
from src.corporate_memory.review import ReviewError, decide
from src.corporate_memory.scope import ALL, MemoryReader
from src.corporate_memory.source_gap_routing import SourceGapError, merge_gaps
from src.corporate_memory.source_gaps import SOURCE_GAP, belongs_to_semantic_layer
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo, memory_signal_placements_repo
from src.repositories.improvement_proposals_pg import OPEN_STATUSES, STATUS_EVALUATING, TARGET_KIND_SOURCE_GAP
from src.repositories.memory_signal_placements_pg import MAX_SORT_ATTEMPTS
from src.repositories.memory_signals_pg import ORIGIN_SESSION_ANALYSIS
from src.session_analysis.record import SIGNALS_PROMPT_VERSION
from src.session_analysis.record import SOURCES as CONVERSATION_SOURCES

logger = logging.getLogger(__name__)

BRIEF_PENDING = "brief_pending"
SORTED_AS = "sorted_as"
SEMANTIC_LAYER = "semantic_layer"
SORT_ATTEMPTS = "sort_attempts"
CLOSING_PLACES = frozenset({"definition", "drop", "data_request"})
CONVERSATION_EVIDENCE = "signal"
COUNTS = ("gaps_sorted", "briefs_written", "gaps_merged", "gaps_closed", "questions_sorted", "briefs_consolidated")
UNFINISHED = "unfinished"
SIGNAL_KEYS = (
    "id",
    "source",
    "thread_id",
    "signal_ordinal",
    "conversation_end",
    "user_id",
    "signal_kind",
    "subject",
    "statement",
    "evidence_quote",
    "audience_hint",
    "entities",
    "origin",
    "confirmed_by_user",
    "approved_upstream",
    "agent_id",
)


def _scope(payload: Mapping[str, Any]) -> str:
    return str(payload.get("scope") or ALL)


def _open(proposal: Mapping[str, Any] | None) -> bool:
    return (
        proposal is not None
        and proposal.get("target_kind", TARGET_KIND_SOURCE_GAP) == TARGET_KIND_SOURCE_GAP
        and proposal.get("status") in OPEN_STATUSES
        and proposal.get("status") != STATUS_EVALUATING
    )


def _same_text(left: Any, right: Any) -> bool:
    return " ".join(str(left or "").split()) == " ".join(str(right or "").split())


def _signal(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in SIGNAL_KEYS}


def _conversational(rows: Sequence[Mapping[str, Any]]) -> bool:
    return bool(rows) and all(
        r.get("evidence_kind") == CONVERSATION_EVIDENCE
        and r.get("evidence_source") in CONVERSATION_SOURCES
        and bool(r.get("evidence_thread_id"))
        for r in rows
    )


def _sortable(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("id") and row.get("origin") == ORIGIN_SESSION_ANALYSIS and row.get("signal_kind") == SOURCE_GAP:
            found.setdefault(str(row["id"]), _signal(row))
    return list(found.values())


def _stand_in(gap: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    payload = gap.get("payload") or {}
    return {
        "id": str(gap["id"]),
        "source": row.get("evidence_source"),
        "thread_id": row.get("evidence_thread_id"),
        "user_id": row.get("evidence_user_id"),
        "signal_kind": SOURCE_GAP,
        "subject": str(payload.get("title") or gap.get("subject") or ""),
        "statement": str(payload.get("statement") or row.get("evidence_statement") or ""),
        "entities": list(payload.get("entities") or []),
        "origin": ORIGIN_SESSION_ANALYSIS,
    }


def _sorted(proposal: Mapping[str, Any]) -> bool:
    payload = proposal.get("payload") or {}
    return bool(payload.get(BRIEF_SUBJECT) or payload.get(SORTED_AS))


def _attempts(proposal: Mapping[str, Any]) -> int:
    value = (proposal.get("payload") or {}).get(SORT_ATTEMPTS)
    return value if isinstance(value, int) else 0


def _considered(briefs: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    fresh = sorted(
        (b for b in briefs if not consolidated(b)), key=lambda p: (str(p.get("created_at") or ""), str(p["id"]))
    )
    seen = sorted(
        (b for b in briefs if consolidated(b)),
        key=lambda p: (str(p.get("created_at") or ""), str(p["id"])),
        reverse=True,
    )
    return [*fresh, *seen][:MAX_CONSOLIDATE_BRIEFS]


def _remark(row: Mapping[str, Any], title: str) -> dict[str, Any]:
    return {
        "id": str(row.get("id") or row["evidence_id"]),
        "subject": str(row.get("subject") or title),
        "statement": str(row.get("evidence_statement") or ""),
        "user_id": row.get("evidence_user_id"),
    }


def _stored(row: Mapping[str, Any]) -> Placement:
    return Placement(
        str(row.get("place") or ""),
        row.get("subject_kind"),
        row.get("subject"),
        bool(row.get("states_rule")),
        str(row.get("reason") or ""),
    )


class _Pass:
    def __init__(self, run: Any, agent: Any, counts: dict[str, int]) -> None:
        self.run = run
        self.agent = agent
        self.counts = counts
        self.proposals = improvement_proposals_repo()
        self.placements = memory_signal_placements_repo()
        self.handled: set[tuple[str, str]] = set()

    def go(self) -> None:
        self._gaps()
        self._regroup()
        self._questions()
        self._consolidate()

    def _guarded(self, what: str, step: Any, *args: Any) -> None:
        try:
            step(*args)
        except (self.agent._Stop, *ACCOUNT_LEVEL_LLM_ERRORS):
            raise
        except Exception:
            logger.exception("memory-improvement: the backlog pass could not handle %s; it is retried next run", what)

    def _gaps(self) -> None:
        reader = MemoryReader.organisation()
        backlog = sorted(
            (
                p
                for p in self.proposals.open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=reader)
                if _open(p)
                and not _sorted(p)
                and _attempts(p) < MAX_SORT_ATTEMPTS
                and not (p.get("payload") or {}).get(self.agent.OFFERED_FOR_KEY)
            ),
            key=lambda p: (str(p.get("created_at") or ""), str(p["id"])),
        )
        evidence = self.placements.gap_evidence([str(p["id"]) for p in backlog])
        for gap in backlog:
            self._guarded(f"gap {gap['id']}", self._sort_gap, gap, evidence.get(str(gap["id"])) or [])

    def _sort_gap(self, gap: dict[str, Any], rows: list[dict[str, Any]]) -> None:
        if not _conversational(rows):
            return
        signals = _sortable(rows)
        if not signals and any(r.get("id") for r in rows):
            return
        first = signals[0] if signals else _stand_in(gap, rows[0])
        covered = belongs_to_semantic_layer(first, self.run.semantic_coverage)
        stored = self.placements.placed([first["id"]]).get(first["id"]) if signals else None
        if covered and stored is not None and not self.agent.access_brief(stored, None):
            return
        placement = _stored(stored) if stored is not None else self.run._sort(first)
        if placement is None:
            self._attempted(str(gap["id"]))
            return
        if covered and not self.agent.access_brief(stored, placement):
            self._leave_to_semantic_layer(str(gap["id"]))
            return
        if stored is None:
            self.counts["gaps_sorted"] += 1
        scope = self._reach(_scope(gap.get("payload") or {}))
        if placement.place in CLOSING_PLACES:
            self._close(str(gap["id"]), placement, signals, scope, first)
            return
        if placement.place != "brief":
            self._mark(str(gap["id"]), {SORTED_AS: placement.place}, placement, signals, scope)
            return
        marks = {BRIEF_SUBJECT: placement.subject, BRIEF_KIND: placement.subject_kind, BRIEF_PENDING: True}
        marked = self._mark(str(gap["id"]), marks, placement, signals, scope)
        if marked and signals and stored is None and placement.states_rule:
            self.run.handle({**first, "signal_kind": self.agent.RULE_KIND, self.agent.SORTED_KEY: True}, self.handled)

    def _reach(self, scope: str) -> Callable[[Mapping[str, Any]], str | None]:
        return lambda signal: scope if scope != ALL else self.run._placement_scope(signal)

    def _leave_to_semantic_layer(self, gap_id: str) -> None:
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is None or not _open(proposal) or _sorted(proposal):
                return
            self.proposals.set_payload_value(gap_id, SORTED_AS, SEMANTIC_LAYER, conn=conn)

    def _attempted(self, gap_id: str) -> None:
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is None or not _open(proposal) or _sorted(proposal):
                return
            self.proposals.set_payload_value(gap_id, SORT_ATTEMPTS, _attempts(proposal) + 1, conn=conn)

    def _place_all(
        self,
        signals: Sequence[Mapping[str, Any]],
        placement: Placement,
        scope: str | Callable[[Mapping[str, Any]], str | None],
        proposal_id: str | None,
        conn: Any,
    ) -> None:
        for signal in signals:
            self.placements.place(
                str(signal["id"]),
                place=placement.place,
                subject_kind=placement.subject_kind,
                subject=placement.subject,
                scope=scope if isinstance(scope, str) else scope(signal),
                states_rule=placement.states_rule,
                reason=placement.reason,
                proposal_id=proposal_id,
                conn=conn,
            )

    def _mark(
        self,
        gap_id: str,
        marks: Mapping[str, Any],
        placement: Placement,
        signals: list[dict[str, Any]],
        scope: Callable[[Mapping[str, Any]], str | None],
    ) -> bool:
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is None or not _open(proposal) or _sorted(proposal):
                return False
            payload = {**(proposal.get("payload") or {}), **marks}
            findings = list(proposal.get("directive_findings") or [])
            if not self.proposals.rewrite_payload(gap_id, payload=payload, directive_findings=findings, conn=conn):
                return False
            self._place_all(signals, placement, scope, gap_id if placement.place == "brief" else None, conn)
        return True

    def _close(
        self,
        gap_id: str,
        placement: Placement,
        signals: list[dict[str, Any]],
        scope: Callable[[Mapping[str, Any]], str | None],
        first: dict[str, Any],
    ) -> None:
        request_id: str | None = None
        if placement.place == "data_request":
            outcome, request_id = file_found_report(first, placement.subject or str(first.get("subject") or ""))
            if outcome not in FILED_OUTCOMES:
                logger.info(
                    "memory-improvement: backlog gap %s stays open; no Data Request was filed (%s)", gap_id, outcome
                )
                if not signals:
                    self._attempted(gap_id)
                    return
                with memory_items_repo().transaction() as conn:
                    self._place_all(signals, placement, scope, None, conn)
                return
        try:
            with memory_items_repo().transaction() as conn:
                decide(
                    gap_id,
                    decision="reject",
                    actor_id=IMPROVEMENT_AGENT_ACTOR,
                    note=f"Placed as {placement.place} by the Brain",
                    policy_decision="auto",
                    within=conn,
                )
                self._place_all(signals, placement, scope, None, conn)
        except ReviewError as exc:
            logger.info("memory-improvement: backlog gap %s was not closed: %s", gap_id, exc.code)
            with memory_items_repo().transaction() as conn:
                self._place_all(signals, placement, scope, None, conn)
        else:
            self.counts["gaps_closed"] += 1
        if request_id is not None and signals:
            self.placements.set_proposal(str(first["id"]), request_id)

    def _regroup(self) -> None:
        reader = MemoryReader.organisation()
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for proposal in sorted(
            self.proposals.open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=reader),
            key=lambda p: (str(p.get("created_at") or ""), str(p["id"])),
        ):
            payload = proposal.get("payload") or {}
            if _open(proposal) and payload.get(BRIEF_SUBJECT) and payload.get(BRIEF_KIND):
                key = (str(payload[BRIEF_KIND]), str(payload[BRIEF_SUBJECT]), _scope(payload))
                groups.setdefault(key, []).append(proposal)
        for (kind, subject, _), members in groups.items():
            if len(members) > 1 or any((m.get("payload") or {}).get(BRIEF_PENDING) for m in members):
                self._guarded(
                    f"brief {subject}", self._write_group, members, Placement("brief", kind, subject, False, "")
                )

    def _write_group(self, members: list[dict[str, Any]], placement: Placement) -> None:
        if self.run.deadline - time.monotonic() < self.agent.MIN_CALL_SECONDS:
            raise self.agent._Stop
        ids = [str(m["id"]) for m in members]
        before = self.placements.gap_evidence(ids)
        target_id = ids[0]
        if len(ids) > 1:
            try:
                target_id = merge_gaps(ids, actor_id=IMPROVEMENT_AGENT_ACTOR, mark_target={BRIEF_PENDING: True})
            except SourceGapError as exc:
                logger.info(
                    "memory-improvement: backlog briefs for %s were not merged: %s", placement.subject, exc.code
                )
                return
            self.counts["gaps_merged"] += len(ids) - 1
            self._repoint(target_id, [i for i in ids if i != target_id], before)
        target = next(m for m in members if str(m["id"]) == target_id)
        payload = target.get("payload") or {}
        written = not payload.get(BRIEF_PENDING)
        own = {str(r["evidence_id"]) for r in before.get(target_id) or []}
        rows = self.placements.gap_evidence([target_id]).get(target_id) or []
        title = str(payload.get("title") or target.get("subject") or "")
        remarks = [_remark(r, title) for r in rows if not written or str(r["evidence_id"]) not in own]
        expected = str(payload.get("statement") or "")
        brief = (
            self._write(remarks, placement, [target] if written else [])
            if remarks
            else BriefText(None, title, expected)
        )
        if brief is None:
            return
        entities = [str(e) for m in members for e in (m.get("payload") or {}).get("entities") or []]
        if self._rewrite(target_id, brief, expected, placement, entities) and remarks:
            self.counts["briefs_written"] += 1

    def _repoint(self, target_id: str, merged: list[str], evidence: Mapping[str, list[dict[str, Any]]]) -> None:
        signal_ids = [str(r["id"]) for gap_id in merged for r in evidence.get(gap_id) or [] if r.get("id")]
        for signal_id, row in self.placements.placed(signal_ids).items():
            if row.get("place") == "brief" and row.get("proposal_id") in merged:
                self.placements.set_proposal(signal_id, target_id)

    def _write(
        self, remarks: list[dict[str, Any]], placement: Placement, candidates: list[dict[str, Any]]
    ) -> BriefText | None:
        remaining = self.run.deadline - time.monotonic()
        if remaining < self.agent.MIN_CALL_SECONDS:
            raise self.agent._Stop
        try:
            return write_brief(
                self.run.extractor, remarks=remarks, placement=placement, candidates=candidates, timeout_s=remaining
            )
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise self.agent._Stop from exc

    def _rewrite(self, gap_id: str, brief: BriefText, expected: str, placement: Placement, entities: list[str]) -> bool:
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if not _open(proposal):
                return False
            payload = dict(proposal.get("payload") or {})
            if not _same_text(expected, payload.get("statement")):
                return False
            payload.pop(BRIEF_PENDING, None)
            merged_entities = list(dict.fromkeys([*(payload.get("entities") or []), *entities]))
            rewritten = {
                **payload,
                "title": brief.title,
                "statement": brief.statement,
                "entities": merged_entities,
                BRIEF_SUBJECT: placement.subject,
                BRIEF_KIND: placement.subject_kind,
            }
            route = self.agent._gap_route(STATEMENT_FINDING, merged_entities, placement.subject_kind)
            rewritten = routed(rewritten, route, placement.subject_kind)
            findings = [f.to_dict() for f in scan_for_agent_directives(brief.statement)]
            return bool(
                self.proposals.rewrite_payload(gap_id, payload=rewritten, directive_findings=findings, conn=conn)
            )

    def _consolidate(self) -> None:
        reader = MemoryReader.organisation()
        scopes: dict[str, list[dict[str, Any]]] = {}
        for proposal in self.proposals.open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=reader):
            payload = proposal.get("payload") or {}
            if _open(proposal) and payload.get(BRIEF_SUBJECT):
                scopes.setdefault(_scope(payload), []).append(proposal)
        for scope, briefs in scopes.items():
            if len(briefs) > 1 and not all(consolidated(b) for b in briefs):
                self._guarded(f"the briefs of scope {scope}", self._consolidate_scope, _considered(briefs))

    def _consolidate_scope(self, briefs: list[dict[str, Any]]) -> None:
        remaining = self.run.deadline - time.monotonic()
        if remaining < self.agent.MIN_CALL_SECONDS:
            raise self.agent._Stop
        try:
            groups = consolidate_briefs(self.run.extractor, briefs, self.run.tables, timeout_s=remaining)
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise self.agent._Stop from exc
        if groups is None:
            self._consolidate_failed([str(b["id"]) for b in briefs if not consolidated(b)])
            return
        rows = {str(b["id"]): b for b in briefs}
        survivors: list[tuple[str, BriefGroup]] = []
        for group in groups:
            self._guarded(f"brief {group.subject}", self._merge_group, group, survivors)
        merged = {i for _, group in survivors for i in group.ids}
        skipped = {i for group in groups for i in group.ids} - merged
        gone = {i for target, group in survivors for i in group.ids if i != target}
        with memory_items_repo().transaction() as conn:
            for gap_id in rows:
                if gap_id not in gone and gap_id not in skipped:
                    self.proposals.set_payload_value(gap_id, CONSOLIDATED, True, conn=conn)
        for target, group in survivors:
            row = rows[target]
            payload = row.get("payload") or {}
            entities = [str(e) for i in group.ids for e in (rows[i].get("payload") or {}).get("entities") or []]
            pending = {**row, "payload": {**payload, "entities": list(dict.fromkeys(entities)), BRIEF_PENDING: True}}
            placement = Placement("brief", group.kind, group.subject, False, "")
            self._guarded(f"brief {group.subject}", self._write_group, [pending], placement)

    def _consolidate_failed(self, gap_ids: list[str]) -> None:
        with memory_items_repo().transaction() as conn:
            for gap_id in gap_ids:
                proposal = self.proposals.lock(gap_id, conn=conn)
                if proposal is None or not _open(proposal) or consolidated(proposal):
                    continue
                attempts = (proposal.get("payload") or {}).get(CONSOLIDATE_ATTEMPTS)
                tried = (attempts if isinstance(attempts, int) else 0) + 1
                self.proposals.set_payload_value(gap_id, CONSOLIDATE_ATTEMPTS, tried, conn=conn)
                if tried >= MAX_SORT_ATTEMPTS:
                    self.proposals.set_payload_value(gap_id, CONSOLIDATED, True, conn=conn)

    def _merge_group(self, group: BriefGroup, survivors: list[tuple[str, BriefGroup]]) -> None:
        ids = list(group.ids)
        before = self.placements.gap_evidence(ids)
        marks = {BRIEF_SUBJECT: group.subject, BRIEF_KIND: group.kind, BRIEF_PENDING: True}
        try:
            target_id = merge_gaps(ids, actor_id=IMPROVEMENT_AGENT_ACTOR, mark_target=marks)
        except SourceGapError as exc:
            logger.info("memory-improvement: briefs about %s were not consolidated: %s", group.subject, exc.code)
            return
        self.counts["briefs_consolidated"] += len(ids) - 1
        self._repoint(target_id, [i for i in ids if i != target_id], before)
        survivors.append((target_id, group))

    def _questions(self) -> None:
        unplaced: dict[str, list[dict[str, Any]]] = {}
        for row in self.placements.unplaced_questions(SIGNALS_PROMPT_VERSION):
            unplaced.setdefault(str(row["k"]), []).append(row)
        if not unplaced:
            return
        groups = question_groups(self.run)
        for group in list(groups.groups):
            members = [row for key in groups.members(group) for row in unplaced.pop(key, [])]
            if members:
                self._guarded(f"question {group.question_id}", self._sort_group, group, members)

    def _sort_group(self, group: Any, members: list[dict[str, Any]]) -> None:
        first = {**_signal(members[0]), "subject": group.subject}
        placement = self.run._sort(first)
        if placement is None:
            self.placements.note_unsorted([str(m["id"]) for m in members])
            return
        request_id: str | None = None
        if placement.place == "data_request":
            outcome, request_id = file_found_report(members[0], placement.subject or group.subject)
            if outcome not in FILED_OUTCOMES:
                logger.info(
                    "memory-improvement: question %s stays open; no Data Request was filed (%s)",
                    group.question_id,
                    outcome,
                )
                self.placements.note_unsorted([str(m["id"]) for m in members])
                return
        self.counts["questions_sorted"] += 1
        with memory_items_repo().transaction() as conn:
            self._place_all(members, placement, self.run._placement_scope, None, conn)
        if placement.place == "question":
            keys = question_groups(self.run).members(group)
            join_question(self.run, {"id": first["id"], "subject": group.subject}, keys=keys)
        elif placement.place == "data_request":
            if request_id is not None:
                self.placements.set_proposal(str(first["id"]), request_id)
        elif placement.place == "brief":
            self._join_brief(first, members, placement)

    def _join_brief(self, first: dict[str, Any], members: list[dict[str, Any]], placement: Placement) -> None:
        from src.corporate_memory.briefs import join_brief

        proposal_id = join_brief(self.run, _signal(members[0]), placement)
        if proposal_id is None:
            return
        rest = [self.agent._evidence(_signal(member)) for member in members[1:]]
        if rest:
            try:
                self.proposals.add_evidence(proposal_id, rest)
            except ValueError:
                logger.info("memory-improvement: brief %s closed before the other askers were added", proposal_id)
        for member in members[1:]:
            self.placements.set_proposal(str(member["id"]), proposal_id)
        if placement.states_rule:
            self.run.handle(
                {**_signal(members[0]), "signal_kind": self.agent.RULE_KIND, self.agent.SORTED_KEY: True}, self.handled
            )


def regroup_backlog(run: Any, *, budget_s: float) -> dict[str, int]:
    from src.corporate_memory import improvement_agent as agent

    counts = dict.fromkeys(COUNTS, 0)
    kept = run.deadline
    run.deadline = min(kept, time.monotonic() + max(budget_s, 0.0))
    try:
        _Pass(run, agent, counts).go()
    except agent._Stop:
        run.stats["stopped_early"] = True
        counts[UNFINISHED] = 1
    except ACCOUNT_LEVEL_LLM_ERRORS:
        raise
    except Exception:
        logger.exception("memory-improvement: the backlog pass stopped; the rest of the run goes on")
    finally:
        run.deadline = kept
    return counts
