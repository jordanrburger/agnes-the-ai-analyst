from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from connectors.llm.exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRefusalError,
)
from src.anonymization import redact_contact_details
from src.corporate_memory.improvement_prompt import (
    DECISION_ACTIONS,
    DECISION_SCHEMA,
    DECISION_SCHEMA_WITHOUT_DOMAINS,
    MAX_STATEMENT_WORDS,
    STATEMENT_FINDING,
    STATEMENT_KINDS,
    STATEMENT_RULE,
    build_decision_prompt,
    collapse,
    system_prompt,
)
from src.corporate_memory.retrieval import Candidate
from src.corporate_memory.source_gaps import SOURCE_GAP
from src.observability.llm_context import llm_context

MAX_DECISION_TOKENS = 6000
MAX_TITLE_CHARS = 120
MAX_STATEMENT_CHARS = 1000
_ITEM_ACTIONS = frozenset({"update", "retire", "resolve_conflict"})
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
MAX_STATEMENT_SENTENCES = 2
_ID_KIND_PREFIXES = ("item ", "proposal ")
ACCOUNT_LEVEL_LLM_ERRORS = (LLMAuthError, LLMQuotaExhaustedError, LLMModelNotFoundError)
PER_CALL_LLM_ERRORS = (LLMFormatError, LLMRefusalError)


@dataclass(frozen=True)
class Decision:
    action: str
    target_id: str | None
    conflict_item_ids: tuple[str, ...]
    title: str
    statement: str
    domain_ids: tuple[str, ...]
    reason: str
    fallback: bool
    statement_kind: str = STATEMENT_RULE


def _shown_id(value: Any) -> str:
    text = str(value or "").strip().strip("[]").strip()
    for prefix in _ID_KIND_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
    return text


def _ids(value: Any) -> list[str]:
    return [_shown_id(entry) for entry in value] if isinstance(value, list) else []


def within_ceiling(text: str) -> str:
    kept: list[str] = []
    for sentence in _SENTENCE_END.split(text)[:MAX_STATEMENT_SENTENCES]:
        if len(" ".join([*kept, sentence]).split()) > MAX_STATEMENT_WORDS:
            break
        kept.append(sentence)
    if kept:
        return " ".join(kept)
    words = text.split()
    return " ".join(words[:MAX_STATEMENT_WORDS]) + ("…" if len(words) > MAX_STATEMENT_WORDS else "")


def _statement(value: Any) -> str:
    return within_ceiling(redact_contact_details(collapse(value, MAX_STATEMENT_CHARS)))


def fallback_decision(signal: dict, reason: str) -> Decision:
    return Decision(
        action="create",
        target_id=None,
        conflict_item_ids=(),
        title=redact_contact_details(collapse(signal.get("subject"), MAX_TITLE_CHARS)),
        statement=_statement(signal.get("statement")),
        domain_ids=(),
        reason=reason,
        fallback=True,
        statement_kind=STATEMENT_FINDING if signal.get("signal_kind") == SOURCE_GAP else STATEMENT_RULE,
    )


def parse_decision(
    payload: Any, signal: dict, ranked: Sequence[tuple[Candidate, float]], known_domain_ids: Collection[str]
) -> Decision:
    if not isinstance(payload, dict) or payload.get("action") not in DECISION_ACTIONS:
        return fallback_decision(signal, "unusable model reply")
    action = payload["action"]
    items = {c.id: c for c, _ in ranked if c.kind == "item"}
    proposals = {c.id: c for c, _ in ranked if c.kind == "proposal"}
    target = _shown_id(payload.get("target_id")) or None
    if action in _ITEM_ACTIONS and target not in items:
        return fallback_decision(signal, f"{action} named an item that was not shown")
    if action == "attach" and target not in proposals:
        return fallback_decision(signal, "attach named a proposal that was not shown")
    if action in ("create", "no_change"):
        target = None
    named = [i for i in _ids(payload.get("conflict_item_ids")) if i and i != target]
    if action == "resolve_conflict" and any(i not in items for i in named):
        return fallback_decision(signal, "resolve_conflict named an item that was not shown")
    conflicts = tuple(dict.fromkeys(i for i in named if i in items))
    if action != "resolve_conflict":
        conflicts = ()
    statement = _statement(payload.get("statement"))
    if action in ("create", "update", "resolve_conflict") and not statement:
        statement = _statement(signal.get("statement"))
    statement_kind = payload.get("statement_kind")
    domains = tuple(dict.fromkeys(d for d in _ids(payload.get("domain_ids")) if d in known_domain_ids))
    if not domains and target in items:
        domains = items[target].domain_ids
    return Decision(
        action=action,
        target_id=target,
        conflict_item_ids=conflicts,
        title=redact_contact_details(
            collapse(payload.get("title"), MAX_TITLE_CHARS) or collapse(signal.get("subject"), MAX_TITLE_CHARS)
        ),
        statement=statement,
        domain_ids=domains,
        reason=redact_contact_details(collapse(payload.get("reason"), 500)),
        fallback=False,
        statement_kind=statement_kind if statement_kind in STATEMENT_KINDS else STATEMENT_RULE,
    )


def decide_signal(
    signal: dict,
    ranked: Sequence[tuple[Candidate, float]],
    domains: Sequence[dict],
    extractor,
    *,
    policy: str | None = None,
    timeout_s: float | None = None,
    with_domains: bool = True,
) -> Decision:
    try:
        with llm_context(
            workload="corporate_memory",
            purpose="memory_improvement",
            subject_id=f"{signal.get('source')}/{signal.get('thread_id')}#{signal.get('signal_ordinal')}",
        ):
            payload = extractor.extract_json(
                prompt=build_decision_prompt(signal, ranked, domains, with_domains=with_domains),
                max_tokens=MAX_DECISION_TOKENS,
                json_schema=DECISION_SCHEMA if with_domains else DECISION_SCHEMA_WITHOUT_DOMAINS,
                schema_name="memory_improvement",
                system=system_prompt(policy, with_domains=with_domains),
                timeout_s=timeout_s,
            )
    except PER_CALL_LLM_ERRORS:
        return fallback_decision(signal, "model error")
    return parse_decision(payload, signal, ranked, {d["id"] for d in domains})
