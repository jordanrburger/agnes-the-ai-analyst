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
from src.corporate_memory.policy import CONFLICT_AWARE_KEY, IMPROVEMENT_AGENT_ACTOR
from src.corporate_memory.question_join import join_question, question_groups
from src.corporate_memory.remark_sort import SORT_VERSION, SORT_VERSION_KEY, Placement, subject_key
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
SORT_ATTEMPTS = "sort_attempts"
RESORT_ATTEMPTS = "resort_attempts"
RESORT_STAGED = "resort_staged"
MAX_TITLE_REMARK_CHARS = 120
CLOSING_PLACES = frozenset({"definition", "drop", "data_request"})
CONVERSATION_EVIDENCE = "signal"
COUNTS = (
    "gaps_sorted",
    "gaps_resorted",
    "remarks_resorted",
    "gaps_split",
    "briefs_written",
    "gaps_merged",
    "gaps_closed",
    "questions_sorted",
    "briefs_consolidated",
)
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


def _sortable(
    rows: Sequence[Mapping[str, Any]], kinds: frozenset[str] = frozenset({SOURCE_GAP})
) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("id") and row.get("origin") == ORIGIN_SESSION_ANALYSIS and row.get("signal_kind") in kinds:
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


def _attempts(proposal: Mapping[str, Any], key: str = SORT_ATTEMPTS) -> int:
    value = (proposal.get("payload") or {}).get(key)
    return value if isinstance(value, int) else 0


def _stale_version(proposal: Mapping[str, Any]) -> bool:
    version = (proposal.get("payload") or {}).get(SORT_VERSION_KEY)
    return (version if isinstance(version, int) else 0) < SORT_VERSION


def _stale_brief(proposal: Mapping[str, Any]) -> bool:
    return bool((proposal.get("payload") or {}).get(BRIEF_SUBJECT)) and _stale_version(proposal)


def _group_key(placement: Placement, signal_id: str = "") -> tuple[str, ...]:
    if placement.place == "brief":
        return ("brief", *subject_key(placement.subject_kind, placement.subject))
    if placement.place == "data_request":
        return ("data_request", signal_id)
    return (placement.place,)


def _staged(proposal: Mapping[str, Any]) -> dict[str, Placement]:
    staged = (proposal.get("payload") or {}).get(RESORT_STAGED)
    if not isinstance(staged, Mapping) or staged.get("version") != SORT_VERSION:
        return {}
    found: dict[str, Placement] = {}
    for signal_id, value in (staged.get("placements") or {}).items():
        if isinstance(value, list) and len(value) == 5:
            found[str(signal_id)] = Placement(str(value[0]), value[1], value[2], bool(value[3]), str(value[4]))
    return found


def _gap_title(signal: Mapping[str, Any]) -> str:
    text = " ".join(str(signal.get("subject") or signal.get("statement") or "").split())
    return text[:MAX_TITLE_REMARK_CHARS]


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
        self._resort()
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
        signals = _sortable(rows, frozenset({SOURCE_GAP}) if _stale_version(gap) else self.agent.SORTED_KINDS)
        if not signals and any(r.get("id") for r in rows):
            return
        if len(signals) > 1:
            self._split(gap, rows, signals)
            return
        first = signals[0] if signals else _stand_in(gap, rows[0])
        stored = self.placements.placed([first["id"]]).get(first["id"]) if signals else None
        if belongs_to_semantic_layer(first, self.run.semantic_coverage) and not self.agent.access_brief(stored, None):
            return
        placement = _stored(stored) if stored is not None else self.run._sort(first)
        if placement is None:
            self._attempted(str(gap["id"]))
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
        marks = {
            BRIEF_SUBJECT: placement.subject,
            BRIEF_KIND: placement.subject_kind,
            BRIEF_PENDING: True,
            SORT_VERSION_KEY: SORT_VERSION,
        }
        marked = self._mark(str(gap["id"]), marks, placement, signals, scope)
        if marked and signals and stored is None and placement.states_rule:
            self.run.handle({**first, "signal_kind": self.agent.RULE_KIND, self.agent.SORTED_KEY: True}, self.handled)

    def _resort(self) -> None:
        reader = MemoryReader.organisation()
        stale = sorted(
            (
                p
                for p in self.proposals.open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=reader)
                if _open(p) and _stale_brief(p) and not (p.get("payload") or {}).get(self.agent.OFFERED_FOR_KEY)
            ),
            key=lambda p: (str(p.get("created_at") or ""), str(p["id"])),
        )
        evidence = self.placements.gap_evidence([str(p["id"]) for p in stale])
        for gap in stale:
            rows = evidence.get(str(gap["id"])) or []
            signals = _sortable(rows, self.agent.SORTED_KINDS) if _conversational(rows) else []
            if signals:
                self._guarded(f"brief {gap['id']}", self._split, gap, rows, signals)
            else:
                self._set_version(str(gap["id"]))

    def _set_version(self, gap_id: str) -> None:
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is not None and _open(proposal):
                self.proposals.set_payload_value(gap_id, SORT_VERSION_KEY, SORT_VERSION, conn=conn)

    def _stage(self, gap_id: str, staged: Mapping[str, Placement]) -> None:
        value = {
            "version": SORT_VERSION,
            "placements": {
                signal_id: [p.place, p.subject_kind, p.subject, p.states_rule, p.reason]
                for signal_id, p in staged.items()
            },
        }
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is not None and _open(proposal):
                self.proposals.set_payload_value(gap_id, RESORT_STAGED, value, conn=conn)
        self.counts["remarks_resorted"] += 1

    def _split_failed(self, gap: Mapping[str, Any]) -> None:
        gap_id = str(gap["id"])
        if not _sorted(gap):
            self._attempted(gap_id)
            return
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is None or not _open(proposal):
                return
            tried = _attempts(proposal, RESORT_ATTEMPTS) + 1
            self.proposals.set_payload_value(gap_id, RESORT_ATTEMPTS, tried, conn=conn)
            if tried >= MAX_SORT_ATTEMPTS:
                self.proposals.set_payload_value(gap_id, SORT_VERSION_KEY, SORT_VERSION, conn=conn)

    def _split(self, gap: dict[str, Any], rows: list[dict[str, Any]], signals: list[dict[str, Any]]) -> None:
        gap_id = str(gap["id"])
        stored = self.placements.placed([str(s["id"]) for s in signals])
        fresh = {str(s["id"]) for s in signals if str(s["id"]) not in stored}
        reuse = not _sorted(gap) and not _stale_version(gap)
        last_try = _attempts(gap, RESORT_ATTEMPTS if _sorted(gap) else SORT_ATTEMPTS) + 1 >= MAX_SORT_ATTEMPTS
        staged = _staged(gap)
        sorted_signals: list[tuple[dict[str, Any], Placement]] = []
        for signal in signals:
            kept = stored.get(str(signal["id"]))
            if belongs_to_semantic_layer(signal, self.run.semantic_coverage) and not self.agent.access_brief(
                kept, None
            ):
                continue
            signal_id = str(signal["id"])
            if signal_id in staged:
                placement: Placement | None = staged[signal_id]
            elif reuse and kept is not None:
                placement = _stored(kept)
            else:
                placement = self.run._sort(signal)
                if placement is not None:
                    staged[signal_id] = placement
                    self._stage(gap_id, staged)
            if placement is None and not last_try:
                self._split_failed(gap)
                return
            if placement is not None:
                sorted_signals.append((signal, placement))
        if not sorted_signals:
            if _sorted(gap):
                self._set_version(gap_id)
            return
        groups: dict[tuple[str, ...], list[tuple[dict[str, Any], Placement]]] = {}
        for signal, placement in sorted_signals:
            groups.setdefault(_group_key(placement, str(signal["id"])), []).append((signal, placement))
        ordered = sorted(groups.values(), key=lambda g: (g[0][1].place != "brief", -len(g)))
        keep, *others = ordered
        evidence_of: dict[str, list[str]] = {}
        for row in rows:
            if row.get("id"):
                evidence_of.setdefault(str(row["id"]), []).append(str(row["evidence_id"]))
        scope = self._reach(_scope(gap.get("payload") or {}))
        settle: list[tuple[str, list[tuple[dict[str, Any], Placement]]]] = []
        with memory_items_repo().transaction() as conn:
            proposal = self.proposals.lock(gap_id, conn=conn)
            if proposal is None or not _open(proposal):
                return
            if _sorted(proposal) and not _stale_brief(proposal):
                return
            payload = dict(proposal.get("payload") or {})
            for group in others:
                new_id = self._split_off(payload, group, gap_id, evidence_of, scope, conn)
                settle.append((new_id, group))
            placement = keep[0][1]
            if _group_key(placement) != ("brief", *subject_key(payload.get(BRIEF_KIND), payload.get(BRIEF_SUBJECT))):
                payload.pop("metric_id", None)
            payload = {
                k: v
                for k, v in payload.items()
                if k not in (BRIEF_SUBJECT, BRIEF_KIND, BRIEF_PENDING, CONSOLIDATED, RESORT_STAGED)
            }
            payload[SORT_VERSION_KEY] = SORT_VERSION
            if placement.place == "brief":
                payload.update(
                    {BRIEF_SUBJECT: placement.subject, BRIEF_KIND: placement.subject_kind, BRIEF_PENDING: True}
                )
            findings = list(proposal.get("directive_findings") or [])
            if not self.proposals.rewrite_payload(gap_id, payload=payload, directive_findings=findings, conn=conn):
                return
            self._overwrite(keep, scope, gap_id if placement.place == "brief" else None, conn)
        self.counts["gaps_resorted"] += 1
        self.counts["gaps_split"] += len(others)
        if keep[0][1].place != "brief":
            settle.insert(0, (gap_id, keep))
        for target_id, group in settle:
            if group[0][1].place != "brief":
                self._guarded(f"gap {target_id}", self._settle, target_id, group, scope)
        for signal, placement in sorted_signals:
            if placement.place == "brief" and placement.states_rule and str(signal["id"]) in fresh:
                self.run.handle(
                    {**signal, "signal_kind": self.agent.RULE_KIND, self.agent.SORTED_KEY: True}, self.handled
                )

    def _split_off(
        self,
        payload: Mapping[str, Any],
        group: list[tuple[dict[str, Any], Placement]],
        from_id: str,
        evidence_of: Mapping[str, list[str]],
        scope: Callable[[Mapping[str, Any]], str | None],
        conn: Any,
    ) -> str:
        first, placement = group[0]
        entities = list(dict.fromkeys(str(e) for signal, _ in group for e in signal.get("entities") or []))
        split: dict[str, Any] = {
            "title": _gap_title(first),
            "statement": str(first.get("statement") or ""),
            "scope": _scope(payload),
            "entities": entities,
            "reason": placement.reason,
            CONFLICT_AWARE_KEY: True,
            SORT_VERSION_KEY: SORT_VERSION,
        }
        for key in ("domain_ids", "gap_kind", "metric_id"):
            if payload.get(key) and not (key == "metric_id" and placement.place == "brief"):
                split[key] = payload[key]
        if placement.place == "brief":
            route = self.agent._gap_route(STATEMENT_FINDING, entities, placement.subject_kind)
            split = routed({**split, **route}, route, placement.subject_kind)
            split.update({BRIEF_SUBJECT: placement.subject, BRIEF_KIND: placement.subject_kind, BRIEF_PENDING: True})
        created = self.proposals.create(
            action="create",
            subject=split["title"],
            payload=split,
            created_by=IMPROVEMENT_AGENT_ACTOR,
            directive_findings=[f.to_dict() for f in scan_for_agent_directives(split["statement"])],
            target_kind=TARGET_KIND_SOURCE_GAP,
            conn=conn,
        )
        new_id = str(created["id"])
        moving = [e for signal, _ in group for e in evidence_of.get(str(signal["id"])) or []]
        self.proposals.move_evidence_rows(moving, from_id, new_id, conn=conn)
        self._overwrite(group, scope, new_id if placement.place == "brief" else None, conn)
        return new_id

    def _overwrite(
        self,
        group: list[tuple[dict[str, Any], Placement]],
        scope: Callable[[Mapping[str, Any]], str | None],
        proposal_id: str | None,
        conn: Any,
    ) -> None:
        for signal, placement in group:
            self.placements.overwrite(
                str(signal["id"]),
                place=placement.place,
                subject_kind=placement.subject_kind,
                subject=placement.subject,
                scope=scope(signal),
                states_rule=placement.states_rule,
                reason=placement.reason,
                proposal_id=proposal_id,
                conn=conn,
            )

    def _settle(
        self,
        gap_id: str,
        group: list[tuple[dict[str, Any], Placement]],
        scope: Callable[[Mapping[str, Any]], str | None],
    ) -> None:
        signals = [signal for signal, _ in group]
        placement = group[0][1]
        if placement.place in CLOSING_PLACES:
            self._close(gap_id, placement, signals, scope, signals[0])
        else:
            self._mark(gap_id, {SORTED_AS: placement.place}, placement, signals, scope)

    def _reach(self, scope: str) -> Callable[[Mapping[str, Any]], str | None]:
        return lambda signal: scope if scope != ALL else self.run._placement_scope(signal)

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
            if (
                _open(proposal)
                and payload.get(BRIEF_SUBJECT)
                and payload.get(BRIEF_KIND)
                and not _stale_brief(proposal)
            ):
                key = (*subject_key(payload[BRIEF_KIND], payload[BRIEF_SUBJECT]), _scope(payload))
                groups.setdefault(key, []).append(proposal)
        for members in groups.values():
            first = members[0].get("payload") or {}
            kind, subject = str(first[BRIEF_KIND]), str(first[BRIEF_SUBJECT])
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
                self.proposals.rewrite_payload(
                    gap_id, payload=rewritten, directive_findings=findings, conn=conn, subject=brief.title
                )
            )

    def _consolidate(self) -> None:
        reader = MemoryReader.organisation()
        scopes: dict[str, list[dict[str, Any]]] = {}
        for proposal in self.proposals.open_for_target_kind(TARGET_KIND_SOURCE_GAP, reader=reader):
            payload = proposal.get("payload") or {}
            if _open(proposal) and payload.get(BRIEF_SUBJECT) and not _stale_brief(proposal):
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
