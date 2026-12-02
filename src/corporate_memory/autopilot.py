from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.observability.brain_step import Step, brain_step
from src.corporate_memory.scope import MemoryReader

logger = logging.getLogger(__name__)

AUTOPILOT_ACTOR = "agnes-autopilot"
AUTOPILOT_NAME = "Agnes"
HELD_CONFLICT = "conflict"
HELD_DEFINED_TERMS = "defined_terms"
HELD_WIDENS = "widens_item"
HELD_ADMIN_ONLY = "admin_only"
HELD_PROMOTION = "promotion"
HELD_PASSED_TO_OWNERS = "passed_to_owners"
HELD_RESTRICTED_SOURCE = "restricted_source"
APPROVED = "approved"
REJECTED = "rejected"
SWEEP_LIMIT = 20
MAX_SWEEP_LIMIT = 200
JUDGE_TIMEOUT_SECONDS = 60.0
TRIMMED_NOTE = "Kept only what the person said."
REPAIRED_NOTE = "Kept what the stored fact already said."
GONE_NOTE = "The stored item it disputes is no longer in the Brain."


def autopilot_on() -> bool:
    from app.instance_config import get_memory_config
    from app.switches import switch_value

    try:
        return bool(switch_value("brain_autopilot")) and get_memory_config() is not None
    except Exception:
        logger.warning("brain autopilot: could not read the switch; treated as off", exc_info=True)
        return False


def held_for_people(
    proposal: dict[str, Any], *, target_scope: str | None = None, manifest_unknown: bool = False
) -> str | None:
    from src.corporate_memory.conflict_owner import is_conflict
    from src.corporate_memory.policy import DEFINED_TERMS_KEY, holds_promotion, widened_scope
    from src.corporate_memory.reach import widening_allowed
    from src.repositories.improvement_proposals_pg import PASSED_TO_OWNERS_KEY

    from src.corporate_memory.agreement import AGREEMENT_KEY

    payload = proposal.get("payload") or {}
    conflict = is_conflict(proposal) or proposal.get("action") == "resolve_conflict" or payload.get("conflict_item_ids")
    agreement = payload.get(AGREEMENT_KEY)
    agreed = isinstance(agreement, dict) and not agreement.get("lost_to")
    if conflict and not agreed:
        return HELD_CONFLICT
    if payload.get(DEFINED_TERMS_KEY):
        return HELD_DEFINED_TERMS
    if widened_scope(proposal, target_scope) is not None and not widening_allowed(proposal, target_scope):
        return HELD_WIDENS
    if payload.get("admin_only") is True:
        return HELD_ADMIN_ONLY
    if holds_promotion(proposal):
        return HELD_PROMOTION
    if payload.get(PASSED_TO_OWNERS_KEY):
        return HELD_PASSED_TO_OWNERS
    if manifest_unknown:
        return HELD_RESTRICTED_SOURCE
    return None


def held_reason(proposal: dict[str, Any]) -> str | None:
    from src.corporate_memory.proposal_dependencies import manifest_blocks_auto
    from src.corporate_memory.review import _target_scope

    return held_for_people(
        proposal, target_scope=_target_scope(proposal), manifest_unknown=manifest_blocks_auto(proposal)
    )


HELD_EXPLANATIONS = {
    HELD_CONFLICT: "It contradicts a stored Memory Item and has not been settled by agreement, "
    "so a person settles which one stands.",
    HELD_DEFINED_TERMS: "It names a term an agreed definition already defines, so a person decides whether it "
    "changes what that term means.",
    HELD_WIDENS: "Approving it would let the item reach more people than it does now, so an admin decides.",
    HELD_ADMIN_ONLY: "An admin moved it here from a source gap or the semantic layer, so an admin decides.",
    HELD_PROMOTION: "Its owner suggested a personal Memory Note for everyone, so a person decides whether it "
    "becomes company memory.",
    HELD_PASSED_TO_OWNERS: "A Memory Curator asked the Decision Owners of its domains to decide it.",
    HELD_RESTRICTED_SOURCE: "Who may read the files its evidence comes from is unknown, so a person decides who it "
    "reaches.",
}
DEFINITIONS_UNREADABLE_EXPLANATION = (
    "The agreed definitions could not be read when it was checked, so a person decides."
)


def _held_terms(payload: dict[str, Any], *, show_definitions: bool) -> tuple[list[dict[str, Any]], bool]:
    from src.corporate_memory.policy import DEFINED_TERMS_KEY
    from src.corporate_memory.source_gaps import DEFINITIONS_UNREADABLE, agreed_terms_matched, read_defined_term_index

    named = [str(name) for name in payload.get(DEFINED_TERMS_KEY) or []]
    unreadable = DEFINITIONS_UNREADABLE in named
    named = [name for name in named if name != DEFINITIONS_UNREADABLE]
    index = read_defined_term_index() if named and show_definitions else None
    terms = [
        {
            "named": name,
            "terms": None
            if index is None
            else [{"kind": t.kind, "name": t.name} for t in agreed_terms_matched(name, index)],
        }
        for name in named
    ]
    return terms, unreadable


def held_explained(proposal: dict[str, Any], *, show_definitions: bool = False) -> dict[str, Any] | None:
    reason = held_reason(proposal)
    if reason is None:
        return None
    if reason != HELD_DEFINED_TERMS:
        return {"reason": reason, "explanation": HELD_EXPLANATIONS[reason], "defined_terms": []}
    terms, unreadable = _held_terms(proposal.get("payload") or {}, show_definitions=show_definitions)
    explanation = DEFINITIONS_UNREADABLE_EXPLANATION if unreadable and not terms else HELD_EXPLANATIONS[reason]
    return {"reason": reason, "explanation": explanation, "defined_terms": terms}


@dataclass
class Settled:
    proposal_id: str
    outcome: str
    reason: str = ""
    item_id: str | None = None
    seconds: float = 0.0
    trimmed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "outcome": self.outcome,
            "reason": self.reason,
            "item_id": self.item_id,
            "seconds": round(self.seconds, 2),
            "trimmed": self.trimmed,
        }


@dataclass
class Judging:
    extractor: Any = None
    neighbours: Callable[[str], list] | None = None
    defined_terms: frozenset[str] | None = None
    results: list[Settled] = field(default_factory=list)
    answered: int = 0
    agreement_calls: int = 0
    agreement_budget: int = SWEEP_LIMIT
    screens: int = 0

    def model(self):
        if self.extractor is None:
            from src.corporate_memory.llm_client import build_memory_extractor

            self.extractor = build_memory_extractor()
        return self.extractor

    def terms(self) -> frozenset[str] | None:
        if self.defined_terms is None:
            from src.corporate_memory.source_gaps import load_defined_terms

            loaded = load_defined_terms()
            if loaded is None:
                return None
            self.defined_terms = loaded
        return self.defined_terms

    def nearest(self, query: str) -> list:
        if self.neighbours is None:
            from src.corporate_memory.retrieval import CandidateIndex, default_embedder, load_candidates

            index = CandidateIndex(load_candidates(), embed=default_embedder())
            self.neighbours = lambda text: [c for c, _ in index.rank(text) if c.kind == "item"]
        return self.neighbours(query)


def _target(proposal: dict[str, Any]) -> dict[str, Any] | None:
    from src.repositories import memory_items_repo

    target_id = proposal.get("target_id")
    if not target_id:
        return None
    return memory_items_repo().get(str(target_id), reader=MemoryReader.organisation())


def audit_decision(proposal_id: str, *, approve: bool, proposal: dict[str, Any], item_id: str | None) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={
            "decision": "approve" if approve else "reject",
            "action": proposal.get("action"),
            "item_id": item_id,
            "decided_as": "autopilot",
        },
        result="success",
        client_kind="system",
    )


def _audit(settled: Settled, proposal: dict[str, Any]) -> None:
    audit_decision(settled.proposal_id, approve=settled.outcome == APPROVED, proposal=proposal, item_id=settled.item_id)


_LABELLED_OUTCOMES = frozenset({"held", "skipped", "error"})


def _judge_step(result: Settled, *args: Any, **kwargs: Any) -> Step:
    return Step(
        decision=result.outcome,
        reason=(result.reason or None) if result.outcome in _LABELLED_OUTCOMES else None,
        subject_ids=[result.proposal_id, result.item_id or ""],
        counts={"trimmed": int(result.trimmed)},
    )


@brain_step("judge", _judge_step)
def settle(proposal_id: str, judging: Judging | None = None) -> Settled:
    from src.corporate_memory.ai_judge import judge
    from src.corporate_memory.review import ReviewError, decide, evidence_withdrawn
    from src.corporate_memory.policy import DEFINED_TERMS_KEY
    from src.corporate_memory.reach import SECRET_REASON, holds_secret, reaches_everyone
    from src.corporate_memory.source_gaps import DEFINITIONS_UNREADABLE, defined_terms_named
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, TARGET_KIND_MEMORY

    started = time.monotonic()
    judging = judging or Judging()

    def done(outcome: str, reason: str = "", item_id: str | None = None) -> Settled:
        result = Settled(proposal_id, outcome, reason, item_id, time.monotonic() - started)
        judging.results.append(result)
        return result

    if not autopilot_on():
        return done("skipped", "brain_autopilot off")
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None or proposal.get("status") not in OPEN_STATUSES:
        return done("skipped", "not open")
    if (proposal.get("target_kind") or TARGET_KIND_MEMORY) != TARGET_KIND_MEMORY:
        return done("skipped", "not a memory proposal")
    held = held_reason(proposal)
    if held == HELD_CONFLICT:
        return _hold_conflict(proposal, judging, done)
    if held is not None:
        return done("held", held)
    if evidence_withdrawn(proposal_id):
        return done("skipped", "evidence withdrawn")
    if not any(row.get("withdrawn_at") is None for row in proposal.get("evidence") or []):
        return done("skipped", "no visible evidence yet")
    payload = proposal.get("payload") or {}
    if (
        proposal.get("action") != "retire"
        and reaches_everyone()
        and holds_secret(payload.get("title"), payload.get("statement"))
    ):
        return _reject(proposal, SECRET_REASON, done)
    known = judging.terms()
    terms = [DEFINITIONS_UNREADABLE] if known is None else defined_terms_named(payload.get("entities") or [], known)
    if terms and proposal.get("action") != "retire":
        improvement_proposals_repo().set_payload_value(proposal_id, DEFINED_TERMS_KEY, terms)
        return done("held", HELD_DEFINED_TERMS)
    query = f"{payload.get('title') or proposal.get('subject')}. {payload.get('statement') or ''}"
    neighbours = [c for c in judging.nearest(query) if c.id != proposal.get("target_id")]
    target = _target(proposal)
    verdict = judge(
        judging.model(),
        proposal,
        target=target,
        neighbours=neighbours,
        defined_terms=terms,
        timeout_s=JUDGE_TIMEOUT_SECONDS,
    )
    if verdict is None:
        return done("error", "the model gave no usable answer; the next sweep retries")
    statement = str(payload.get("statement") or "")
    if _edited_meanwhile(proposal_id, statement):
        return done("skipped", "edited while being judged")
    edits = None
    if verdict.beyond_words or verdict.drops_stored:
        retried = _judge_trimmed(judging, proposal, target, neighbours, terms, repair_update=verdict.drops_stored)
        if retried is not None:
            verdict, edits = retried
    try:
        result = decide(
            proposal_id,
            decision="approve" if verdict.approve else "reject",
            actor_id=AUTOPILOT_ACTOR,
            note=verdict.reason,
            policy_decision="auto",
            edits=edits,
            expected_statement=statement if verdict.approve else None,
        )
    except ReviewError as exc:
        logger.info("brain autopilot: proposal %s not settled: %s", proposal_id, exc.code)
        return done("skipped", exc.code)
    item = result.get("item") or {}
    settled = done(APPROVED if verdict.approve else REJECTED, verdict.reason, item.get("id"))
    settled.trimmed = edits is not None
    _audit(settled, proposal)
    if settled.outcome == APPROVED and settled.item_id:
        _answer_questions(settled.item_id, judging)
    logger.info(
        "brain autopilot: proposal %s %s in %.1fs: %s", proposal_id, settled.outcome, settled.seconds, verdict.reason
    )
    return settled


def _disputed_active(proposal: dict[str, Any]) -> bool:
    from src.corporate_memory.conflict_owner import contradicted_item_ids
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    found = (items.get(i, reader=MemoryReader.organisation()) for i in contradicted_item_ids(proposal))
    target = _target(proposal)
    return (
        target is not None
        and target.get("status") == "active"
        and any(i is not None and i.get("status") == "active" for i in found)
    )


def _reject(proposal: dict[str, Any], reason: str, done: Callable[..., Settled]) -> Settled:
    from src.corporate_memory.review import ReviewError, decide

    try:
        decide(str(proposal["id"]), decision="reject", actor_id=AUTOPILOT_ACTOR, note=reason, policy_decision="auto")
    except ReviewError as exc:
        logger.info("brain autopilot: contradiction %s not dropped: %s", proposal["id"], exc.code)
        return done("skipped", exc.code)
    settled = done(REJECTED, reason)
    _audit(settled, proposal)
    return settled


def _hold_conflict(proposal: dict[str, Any], judging: Judging, done: Callable[..., Settled]) -> Settled:
    from src.company_decisions.memory_conflicts import file_for_proposal
    from src.corporate_memory.ai_judge import screen_conflict
    from src.corporate_memory.conflict_reports import SCREENED_KEY, is_held
    from src.repositories import improvement_proposals_repo

    from src.corporate_memory.agreement import AGREEMENT_KEY, SCREENED_STATEMENT_KEY

    proposal_id = str(proposal["id"])
    payload = proposal.get("payload") or {}
    agreement = payload.get(AGREEMENT_KEY)
    if isinstance(agreement, dict) and agreement.get("lost_to"):
        repo = improvement_proposals_repo()
        repo.set_payload_value(proposal_id, AGREEMENT_KEY, None)
        repo.set_payload_value(proposal_id, SCREENED_KEY, None)
        payload = {k: v for k, v in payload.items() if k not in (AGREEMENT_KEY, SCREENED_KEY)}
        proposal = {**proposal, "payload": payload}
    if not payload.get(SCREENED_KEY) and is_held(proposal):
        improvement_proposals_repo().set_payload_value(proposal_id, SCREENED_KEY, True)
    elif not is_held(proposal):
        if not _disputed_active(proposal):
            return _reject(proposal, GONE_NOTE, done)
        if not any(row.get("withdrawn_at") is None for row in proposal.get("evidence") or []):
            return done("skipped", "no visible evidence yet")
        judging.screens += 1
        verdict = screen_conflict(judging.model(), proposal, target=_target(proposal), timeout_s=JUDGE_TIMEOUT_SECONDS)
        if verdict is None:
            return done("error", "the model gave no usable answer; the next sweep retries")
        if not verdict.approve:
            return _reject(proposal, verdict.reason, done)
        improvement_proposals_repo().set_payload_value(proposal_id, SCREENED_KEY, True)
        improvement_proposals_repo().set_payload_value(
            proposal_id, SCREENED_STATEMENT_KEY, " ".join(str(payload.get("statement") or "").split())
        )
    file_for_proposal(proposal_id)
    agreed = _settle_by_agreement(str(proposal.get("target_id") or ""), judging)
    if agreed is not None:
        _answer_questions(agreed.item_id, judging)
        if proposal_id in (agreed.applied, *agreed.closed):
            outcome = APPROVED if proposal_id == agreed.applied else REJECTED
            return done(outcome, agreed.note, agreed.item_id)
    return done("held", HELD_CONFLICT)


def _answer_questions(item_id: str, judging: Judging) -> None:
    from src.corporate_memory.answered_questions import after_store

    try:
        judging.answered += len(after_store(item_id, judging))
    except Exception:
        logger.exception("brain: open questions answered by %s could not be checked; the next sweep retries", item_id)


def _sweep_questions(judging: Judging, deadline: float | None = None) -> int:
    from src.corporate_memory.answered_questions import sweep as sweep_answered

    if deadline is not None and time.monotonic() >= deadline:
        return 0
    try:
        return len(sweep_answered(judging, deadline=deadline))
    except Exception:
        logger.exception("brain: open questions could not be checked against stored facts")
        return 0


def _settle_by_agreement(item_id: str, judging: Judging):
    from src.corporate_memory.agreement import Deferred, settle_by_agreement

    if not item_id or judging.agreement_calls >= judging.agreement_budget:
        return None

    def model():
        if judging.agreement_calls >= judging.agreement_budget:
            raise Deferred
        judging.agreement_calls += 1
        return judging.model()

    def screen(proposal: dict[str, Any]) -> bool | None:
        from src.corporate_memory.ai_judge import screen_conflict
        from src.repositories import improvement_proposals_repo

        fresh = improvement_proposals_repo().get(str(proposal["id"]), reader=MemoryReader.organisation())
        if fresh is None:
            return False
        try:
            extractor = model()
        except Deferred:
            return None
        verdict = screen_conflict(extractor, fresh, target=_target(fresh), timeout_s=JUDGE_TIMEOUT_SECONDS)
        return None if verdict is None else verdict.approve

    try:
        return settle_by_agreement(item_id, model=model, screen=screen)
    except Exception:
        logger.exception("brain agreement: item %s could not be checked; the next sweep retries", item_id)
        return None


def _edited_meanwhile(proposal_id: str, statement: str) -> bool:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import normalise_statement

    current = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation()) or {}
    now = str((current.get("payload") or {}).get("statement") or "")
    return normalise_statement(now) != normalise_statement(statement)


def _judge_trimmed(
    judging: Judging,
    proposal: dict[str, Any],
    target: dict[str, Any] | None,
    neighbours: list,
    terms: list[str],
    *,
    repair_update: bool = False,
) -> tuple[Any, dict[str, str] | None] | None:
    from src.corporate_memory.ai_judge import Verdict, judge, repair, trim
    from src.repositories.improvement_proposals_pg import normalise_statement

    payload = proposal.get("payload") or {}
    rewrite = repair if repair_update else trim
    trimmed = rewrite(judging.model(), proposal, target=target, timeout_s=JUDGE_TIMEOUT_SECONDS)
    if not trimmed or normalise_statement(trimmed) == normalise_statement(str(payload.get("statement") or "")):
        return None
    second = judge(
        judging.model(),
        {**proposal, "payload": {**payload, "statement": trimmed}},
        target=target,
        neighbours=neighbours,
        defined_terms=terms,
        timeout_s=JUDGE_TIMEOUT_SECONDS,
    )
    if second is None:
        return None
    if not second.approve:
        return second, None
    note = REPAIRED_NOTE if repair_update else TRIMMED_NOTE
    return Verdict(True, f"{note} {second.reason}".strip()), {"statement": trimmed}


def settle_quietly(proposal_id: str, judging: Judging | None = None) -> Settled | None:
    try:
        return settle(proposal_id, judging)
    except Exception:
        logger.exception("brain autopilot: proposal %s could not be settled; the next sweep retries", proposal_id)
        return None


def open_memory_proposal_ids() -> list[str]:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import TARGET_KIND_MEMORY

    rows = improvement_proposals_repo().open_for_target_kind(TARGET_KIND_MEMORY, reader=MemoryReader.organisation())
    return [
        str(r["id"]) for r in sorted(rows, key=lambda r: (r.get("created_at") is None, r.get("created_at"), r["id"]))
    ]


def rejudge_rejected(*, limit: int = SWEEP_LIMIT, extractor=None) -> dict[str, Any]:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import TARGET_KIND_MEMORY

    if not autopilot_on():
        return {"status": "skipped", "reason": "brain_autopilot off"}
    proposals = improvement_proposals_repo()
    ids = proposals.rejected_by(AUTOPILOT_ACTOR, target_kind=TARGET_KIND_MEMORY, reader=MemoryReader.organisation())
    judging = Judging(extractor=extractor, agreement_budget=limit)
    for proposal_id in ids[:limit]:
        if proposals.reopen_rejected(proposal_id, decided_by=AUTOPILOT_ACTOR):
            _audit_reopened(proposal_id)
            settle_quietly(proposal_id, judging)
    return _summary(judging, opened=len(ids), remaining=max(0, len(ids) - limit))


def _audit_reopened(proposal_id: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{proposal_id}",
        params={"decision": "reopen", "decided_as": "autopilot"},
        result="success",
        client_kind="system",
    )


def _summary(judging: Judging, *, opened: int, remaining: int) -> dict[str, Any]:
    counts = {APPROVED: 0, REJECTED: 0, "held": 0, "skipped": 0, "error": 0}
    for result in judging.results:
        counts[result.outcome] = counts.get(result.outcome, 0) + 1
    return {
        "status": "ok",
        "open": opened,
        "remaining": remaining,
        **counts,
        "results": [r.to_dict() for r in judging.results],
    }


def sweep(*, limit: int = SWEEP_LIMIT, deadline: float | None = None, extractor=None) -> dict[str, Any]:
    from src.corporate_memory.conflict_reports import repair_misrouted

    if not autopilot_on():
        return {"status": "skipped", "reason": "brain_autopilot off"}
    judging = Judging(extractor=extractor, agreement_budget=limit)

    def spent() -> bool:
        return len(judging.results) >= limit or (deadline is not None and time.monotonic() >= deadline)

    repaired = repair_misrouted(AUTOPILOT_ACTOR, lambda proposal_id: settle_quietly(proposal_id, judging), stop=spent)
    judged = len(judging.results)
    remaining = int(repaired.pop("left", 0))
    ids = open_memory_proposal_ids()
    for position, proposal_id in enumerate(ids):
        if judged >= limit or (deadline is not None and time.monotonic() >= deadline):
            remaining += len(ids) - position
            break
        screens = judging.screens
        result = settle_quietly(proposal_id, judging)
        if result is None or result.outcome in (APPROVED, REJECTED, "error") or judging.screens > screens:
            judged += 1
    return {
        **_summary(judging, opened=len(ids), remaining=remaining),
        "budget_used": judged,
        "repaired": repaired,
        "questions_answered": judging.answered + _sweep_questions(judging, deadline),
    }


def improve_at_once(source: str, thread_id: str, status: Any) -> bool:
    from app.worker.kinds_corporate_memory import enqueue_conversation_improvement
    from src.corporate_memory.capture import CaptureStatus
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    if status is not CaptureStatus.STORED or not autopilot_on():
        return False
    reader = MemoryReader.organisation()
    try:
        signals = memory_signals_repo()
        waiting = signals.unconsumed_conversation(
            source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION, reader=reader
        ) and signals.signals_for_conversation(
            source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION, reader=reader
        )
    except Exception:
        logger.warning(
            "brain autopilot: could not read signals of %s/%s; the hourly run picks them up",
            source,
            thread_id,
            exc_info=True,
        )
        return False
    return bool(waiting) and enqueue_conversation_improvement(source, thread_id)
