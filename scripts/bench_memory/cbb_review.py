from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from scripts.bench_memory.cbb_agnes import OPEN_PROPOSALS, Driver
from scripts.bench_memory.cbb_corpus import SCORED_ROUTES, Tier
from scripts.bench_memory.corpus_run import match_lesson

ORACLE = "scripted-oracle"
APPROVE_ALL = "approve-all"
AUTO = "auto"
APPROVE_ALL_SKIPS = frozenset({"retire", "resolve_conflict"})
APPLYING_ACTIONS = frozenset({"create", "update", "resolve_conflict"})


@dataclass
class ReviewState:
    matches: dict[str, str | None] = field(default_factory=dict)
    approved_lessons: dict[str, str] = field(default_factory=dict)
    lesson_items: dict[str, str] = field(default_factory=dict)
    decisions: dict[str, dict] = field(default_factory=dict)
    judge_errors: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "matches": self.matches,
            "approved_lessons": self.approved_lessons,
            "lesson_items": self.lesson_items,
            "decisions": self.decisions,
            "judge_errors": self.judge_errors,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> ReviewState:
        return cls(**{k: dict(raw.get(k) or {}) for k in cls().to_dict()})


def evidence_threads(proposal: dict) -> list[str]:
    return sorted({str(e["thread_id"]) for e in proposal.get("evidence") or [] if e.get("thread_id")})


def candidate_lessons(tier: Tier, threads: list[str]) -> dict[str, str]:
    lessons = {**tier.lessons, **{s: tier.corpus.lessons[s] for s in tier.seed_lessons}}
    candidates: dict[str, str] = {}
    for thread in threads:
        label = tier.corpus.labels.get(thread)
        named = [e.lesson for e in label.expected if e.lesson] + list(label.seed_items) if label else []
        named += [
            lesson.id
            for lesson in lessons.values()
            if thread in lesson.seed_conversations or any(ref.get("id") == thread for ref in lesson.conversations)
        ]
        for lesson_id in named:
            if lesson_id in tier.corpus.lessons:
                candidates[lesson_id] = tier.corpus.lessons[lesson_id].statement
    return candidates


def is_current(tier: Tier, lesson_id: str, ingested_until: datetime | None) -> bool:
    lesson = tier.corpus.lessons[lesson_id]
    if lesson.route not in SCORED_ROUTES:
        return False
    replaced = tier.superseded.get(lesson_id)
    return not (replaced and ingested_until is not None and replaced[1] <= ingested_until)


def oracle_decision(
    tier: Tier,
    proposal: dict,
    lesson_id: str | None,
    state: ReviewState,
    domain_ids: dict[str, str],
    ingested_until: datetime | None,
    only_lessons: set[str] | None = None,
) -> dict:
    if lesson_id is None:
        return {"decision": "reject", "note": "scripted-oracle: states no lesson of the corpus"}
    if only_lessons is not None and lesson_id not in only_lessons:
        return {"decision": "reject", "note": f"scripted-oracle: {lesson_id} is not a seed lesson"}
    action = proposal["action"]
    if action == "retire":
        stale = {
            item_id for lesson, item_id in state.lesson_items.items() if not is_current(tier, lesson, ingested_until)
        }
        if proposal.get("target_id") in stale:
            return {"decision": "approve", "note": "scripted-oracle: retires a superseded lesson"}
        return {"decision": "reject", "note": "scripted-oracle: retires a current lesson"}
    if not is_current(tier, lesson_id, ingested_until):
        return {"decision": "reject", "note": f"scripted-oracle: {lesson_id} is not a current lesson"}
    if lesson_id in state.approved_lessons:
        return {"decision": "reject", "note": f"scripted-oracle: {lesson_id} is already approved"}
    body: dict[str, Any] = {"decision": "approve", "note": f"scripted-oracle: states {lesson_id}"}
    audience = tier.corpus.lessons[lesson_id].audience
    wanted = domain_ids.get(audience)
    if wanted and list(proposal.get("domain_ids") or []) != [wanted]:
        body["domain_ids"] = [wanted]
    return body


def approve_all_decision(proposal: dict) -> dict | None:
    if proposal["action"] in APPROVE_ALL_SKIPS:
        return None
    return {"decision": "approve", "note": "approve-all"}


def match_new(
    driver: Driver, tier: Tier, judge: Any, state: ReviewState, budget: Any, aliases: dict[str, str] | None = None
) -> list[dict]:
    fresh = []
    for summary in driver.proposals():
        if summary["id"] in state.matches:
            continue
        proposal = driver.proposal(summary["id"])
        threads = evidence_threads(proposal)
        candidates = candidate_lessons(tier, [(aliases or {}).get(t, t) for t in threads])
        statement = proposal.get("statement") or ""
        lesson = None
        if candidates and statement:
            estimate = budget.reserve("judge")
            try:
                lesson = match_lesson(
                    judge, {"id": proposal["id"], "statement": statement}, candidates, state.judge_errors
                )
            finally:
                budget.settle("judge", estimate)
        state.matches[proposal["id"]] = lesson
        fresh.append({**proposal, "evidence_threads": threads, "matched_lesson": lesson})
    return fresh


def _decide(driver: Driver, proposal_id: str, body: dict, reviewer_pat: str) -> tuple[dict | None, str, str | None]:
    try:
        return driver.decide(proposal_id, body, token=reviewer_pat), "curator", None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 403:
            return None, "curator", f"{exc.response.status_code}: {exc.response.text[:300]}"
    try:
        return driver.decide(proposal_id, body), "admin", None
    except httpx.HTTPStatusError as exc:
        return None, "admin", f"{exc.response.status_code}: {exc.response.text[:300]}"


def review(
    driver: Driver,
    tier: Tier,
    policy: str,
    state: ReviewState,
    *,
    reviewer_pat: str,
    domain_ids: dict[str, str],
    ingested_until: datetime | None,
    seed_phase: bool = False,
) -> list[dict]:
    if policy == AUTO and not seed_phase:
        return []
    decided = []
    open_ids = [p["id"] for status in OPEN_PROPOSALS for p in driver.proposals(status=status)]
    for proposal_id in sorted(set(open_ids)):
        if proposal_id in state.decisions:
            continue
        proposal = driver.proposal(proposal_id)
        lesson = state.matches.get(proposal_id)
        if seed_phase or policy == ORACLE:
            body = oracle_decision(
                tier,
                proposal,
                lesson,
                state,
                domain_ids,
                ingested_until,
                only_lessons=set(tier.seed_lessons) if seed_phase else None,
            )
        else:
            body = approve_all_decision(proposal)
            if body is None:
                continue
        result, decided_as, error = _decide(driver, proposal_id, body, reviewer_pat)
        item = (result or {}).get("item") or {}
        record = {
            "proposal_id": proposal_id,
            "decision": body["decision"],
            "edited": sorted(set(body) - {"decision", "note"}),
            "note": body.get("note"),
            "decided_as": decided_as,
            "error": error,
            "item_id": item.get("id"),
            "seed_phase": seed_phase,
        }
        decided.append(record)
        if error is not None:
            continue
        state.decisions[proposal_id] = record
        if body["decision"] == "approve" and lesson and proposal["action"] in APPLYING_ACTIONS:
            state.approved_lessons[lesson] = proposal_id
            if item.get("id"):
                state.lesson_items[lesson] = str(item["id"])
    return decided
