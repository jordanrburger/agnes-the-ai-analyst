from __future__ import annotations

import logging
import time
from typing import Any

from connectors.llm.exceptions import LLMRateLimitError, LLMTimeoutError
from src.corporate_memory.improvement_decision import Decision, decide_signal, fallback_decision
from src.corporate_memory.retrieval import Candidate, CandidateIndex, load_candidates
from src.corporate_memory.review import auto_apply_if_allowed
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.session_analysis.record import SIGNALS_PROMPT_VERSION

logger = logging.getLogger(__name__)

IMPROVEMENT_AGENT_ACTOR = "improvement-agent"
MAX_SIGNALS_PER_RUN = 200
MIN_CALL_SECONDS = 5.0
SKIPPED_KINDS = frozenset({"knowledge_missing"})
PROPOSAL_NOT_OPEN = "proposal_not_open"


class _Stop(Exception):
    pass


def normalise(text: str) -> str:
    return normalise_statement(text)


def _evidence(signal: dict) -> dict[str, Any]:
    return {
        "evidence_kind": "signal",
        "source": signal["source"],
        "thread_id": signal["thread_id"],
        "user_id": signal.get("user_id"),
        "signal_kind": signal.get("signal_kind"),
        "statement": signal.get("statement") or "",
        "evidence_quote": signal.get("evidence_quote") or "",
        "conversation_end": signal.get("conversation_end"),
    }


class _Run:
    def __init__(self, extractor, *, deadline: float, policy: str | None, embed) -> None:
        self.extractor = extractor
        self.deadline = deadline
        self.policy = policy
        self.proposals = improvement_proposals_repo()
        self.index = CandidateIndex(load_candidates(), embed=embed)
        self.domains = [
            {"id": d["id"], "name": d["name"], "description": d.get("description")}
            for d in memory_domains_repo().list(limit=200)
        ]
        self.stats = {
            "conversations": 0,
            "signals": 0,
            "created": 0,
            "attached": 0,
            "no_change": 0,
            "skipped": 0,
            "auto_applied": 0,
            "fallbacks": 0,
            "stopped_early": False,
        }

    def _after_write(self, proposal_id: str) -> None:
        if auto_apply_if_allowed(proposal_id) is not None:
            self.stats["auto_applied"] += 1

    def _attach(self, proposal_id: str, signal: dict) -> bool:
        try:
            self.proposals.add_evidence(proposal_id, [_evidence(signal)])
        except ValueError as exc:
            if str(exc) != PROPOSAL_NOT_OPEN:
                raise
            return False
        self.stats["attached"] += 1
        self._after_write(proposal_id)
        return True

    def _write(self, decision: Decision, signal: dict) -> None:
        payload = {
            "title": decision.title,
            "statement": decision.statement,
            "entities": list(signal.get("entities") or []),
            "audience": "all",
            "domain_ids": list(decision.domain_ids),
            "conflict_item_ids": list(decision.conflict_item_ids),
            "reason": decision.reason,
        }
        findings = [f.to_dict() for f in scan_for_agent_directives(decision.statement)] if decision.statement else []
        proposal = self.proposals.create(
            action=decision.action,
            subject=signal.get("subject") or decision.title,
            payload=payload,
            target_id=decision.target_id,
            created_by=IMPROVEMENT_AGENT_ACTOR,
            directive_findings=findings,
            evidence=[_evidence(signal)],
        )
        self.index.add(Candidate("proposal", proposal["id"], decision.title, decision.statement, decision.domain_ids))
        self.stats["created"] += 1
        if decision.fallback:
            self.stats["fallbacks"] += 1
        self._after_write(proposal["id"])

    def handle(self, signal: dict, handled: set[str]) -> None:
        norm = normalise(signal.get("statement") or "")
        if signal.get("signal_kind") in SKIPPED_KINDS or not norm or norm in handled:
            self.stats["skipped"] += 1
            return
        existing = self.proposals.open_proposal_with_statement(norm)
        if existing is not None and self._attach(existing, signal):
            handled.add(norm)
            return
        remaining = self.deadline - time.monotonic()
        if remaining < MIN_CALL_SECONDS:
            raise _Stop
        ranked = self.index.rank(f"{signal.get('subject')}. {signal.get('statement')}")
        try:
            decision = decide_signal(
                signal, ranked, self.domains, self.extractor, policy=self.policy, timeout_s=remaining
            )
        except (LLMRateLimitError, LLMTimeoutError) as exc:
            raise _Stop from exc
        self.stats["signals"] += 1
        if decision.action == "no_change":
            self.stats["no_change"] += 1
        elif decision.action == "attach" and decision.target_id:
            if not self._attach(decision.target_id, signal):
                self._write(fallback_decision(signal, "attach target closed"), signal)
        else:
            self._write(decision, signal)
        handled.add(norm)


def run_improvement(
    extractor,
    *,
    deadline: float,
    max_signals: int = MAX_SIGNALS_PER_RUN,
    policy: str | None = None,
    embed=None,
) -> dict:
    signals_repo = memory_signals_repo()
    run = _Run(extractor, deadline=deadline, policy=policy, embed=embed)
    budget = max_signals
    for conversation in signals_repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=max_signals):
        source, thread_id = conversation["source"], conversation["thread_id"]
        signals = signals_repo.signals_for_conversation(
            source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION
        )
        if signals and len(signals) > budget and run.stats["conversations"] > 0:
            break
        handled = run.proposals.handled_statements(source=source, thread_id=thread_id)
        try:
            for signal in signals:
                run.handle({**signal, "conversation_end": conversation["conversation_end"]}, handled)
        except _Stop:
            run.stats["stopped_early"] = True
            break
        signals_repo.mark_consumed(
            source=source,
            thread_id=thread_id,
            prompt_version=SIGNALS_PROMPT_VERSION,
            conversation_end=conversation["conversation_end"],
        )
        run.stats["conversations"] += 1
        budget -= max(len(signals), 1)
        if budget <= 0:
            break
    logger.info("memory-improvement: %s", run.stats)
    return run.stats
