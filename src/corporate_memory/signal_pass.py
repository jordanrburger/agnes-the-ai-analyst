from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMError
from src.anonymization import find_contact_details, redact_contact_details
from src.corporate_memory.excerpt import build_excerpt, excerpt_indices
from src.corporate_memory.signal_prompt import (
    AUDIENCE_HINTS,
    SIGNAL_SCHEMA,
    build_signal_prompt,
    repair_instruction,
    system_prompt,
)
from src.observability.llm_context import llm_context
from src.session_analysis.record import ConversationRecord
from src.session_analysis.signals import USER_EVIDENCE_KINDS, KnowledgeSignalRef

MAX_SIGNAL_RESPONSE_TOKENS = 2400

MAX_STATEMENT_CHARS = 600

MAX_ENTITIES = 12

FALLBACK_AUDIENCE = "team"

MIN_EVIDENCE_WORDS = 3

MIN_CHECKED_NUMBER = 10

AUTOPILOT_SWITCH = "brain_autopilot"

FUZZY_QUOTE_RATIO = 0.9

MAX_FALLBACK_QUOTE_CHARS = 400

_NON_WORD = re.compile(r"[\W_]+")

_NUMBER = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)*)(\s?[kKmM]\b)?")

_MINUS_SIGNS = frozenset("-\u2212")

_YEAR_APOSTROPHES = frozenset("'\u2019")

_SCALE = {"k": 1_000, "m": 1_000_000}


class SignalPassError(RuntimeError):
    pass


@dataclass(frozen=True)
class SignalDrop:
    reason: str


@dataclass(frozen=True)
class MemorySignalDraft:
    signal_ordinal: int
    signal_kind: str
    subject: str
    statement: str
    evidence_quote: str
    evidence_turn_ids: tuple[int, ...]
    audience_hint: str | None
    entities: tuple[str, ...]
    pii_findings: tuple[str, ...]
    owner_user_id: str | None = None
    agent_id: str | None = None

    def to_row(self, record: ConversationRecord, *, model: str) -> dict[str, Any]:
        return {
            "signal_ordinal": self.signal_ordinal,
            "user_id": credited_user(record, self.evidence_turn_ids),
            "author_user_id": sole_author(record, self.evidence_turn_ids),
            "signal_kind": self.signal_kind,
            "subject": self.subject,
            "statement": self.statement,
            "evidence_quote": self.evidence_quote,
            "evidence_turn_ids": list(self.evidence_turn_ids),
            "audience_hint": self.audience_hint,
            "entities": list(self.entities),
            "pii_findings": list(self.pii_findings),
            "owner_user_id": self.owner_user_id,
            "agent_id": self.agent_id,
            "model": model,
        }


def credited_user(record: ConversationRecord, turn_ids: Sequence[int]) -> str | None:
    authors = {
        record.messages[i].author_user_id if record.messages[i].by_other_person else record.user_id
        for i in turn_ids
        if 0 <= i < len(record.messages) and record.messages[i].role == "user" and not record.messages[i].by_agent
    }
    authors.discard(None)
    return authors.pop() if len(authors) == 1 else record.user_id


def sole_author(record: ConversationRecord, turn_ids: Sequence[int]) -> str | None:
    if not turn_ids or not record.user_id:
        return None
    for i in turn_ids:
        if not 0 <= i < len(record.messages):
            return None
        message = record.messages[i]
        if message.role != "user" or message.by_other_person or message.by_agent:
            return None
    return record.user_id


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _grouped_by_thousands(groups: list[str]) -> bool:
    return len(groups) > 1 and all(len(group) == 3 for group in groups[1:])


def _plain_digits(digits: str) -> str:
    if "," in digits and "." in digits:
        if digits.rfind(",") > digits.rfind("."):
            return digits.replace(".", "").replace(",", ".")
        return digits.replace(",", "")
    if "," in digits:
        groups = digits.split(",")
        if _grouped_by_thousands(groups):
            return "".join(groups)
        return digits.replace(",", ".") if len(groups) == 2 else "".join(groups)
    groups = digits.split(".")
    if len(groups) > 2 and _grouped_by_thousands(groups):
        return "".join(groups)
    return digits


def _is_negative(text: str, start: int) -> bool:
    if start == 0 or text[start - 1] not in _MINUS_SIGNS:
        return False
    return start == 1 or not text[start - 2].isalnum()


def _is_short_year(text: str, match: re.Match[str]) -> bool:
    if len(match.group(1)) != 2 or match.group(2):
        return False
    before = text[: match.start()].rstrip().lower()
    return before.endswith("fy") or text[match.start() - 1 : match.start()] in _YEAR_APOSTROPHES


def _is_year_label(text: str, match: re.Match[str]) -> bool:
    return len(match.group(1)) == 4 and text[: match.start()].rstrip().lower().endswith("fy")


def _is_plain_year(match: re.Match[str], value: Decimal) -> bool:
    return len(match.group(1)) == 4 and not match.group(2) and 2000 <= value <= 2099


def _reading(text: str, match: re.Match[str], value: Decimal) -> frozenset[tuple[str, Decimal]]:
    if _is_short_year(text, match):
        return frozenset({("year", value + 2000)})
    if _is_year_label(text, match):
        return frozenset({("year", value)})
    if _is_plain_year(match, value):
        return frozenset({("number", value), ("year", value)})
    return frozenset({("number", value)})


def _number_readings(text: str) -> list[frozenset[tuple[str, Decimal]]]:
    readings: list[frozenset[tuple[str, Decimal]]] = []
    for match in _NUMBER.finditer(text):
        digits, suffix = match.group(1), match.group(2)
        try:
            value = Decimal(_plain_digits(digits))
        except InvalidOperation:
            continue
        if suffix:
            value *= _SCALE[suffix.strip().lower()]
        if _is_negative(text, match.start()):
            value = -value
        readings.append(_reading(text, match, value))
    return readings


def unsupported_numbers(statement: str, excerpt: str) -> set[Decimal]:
    present = set().union(*_number_readings(excerpt))
    unsupported: set[Decimal] = set()
    for reading in _number_readings(statement):
        values = [value for _, value in reading]
        if max(abs(value) for value in values) >= MIN_CHECKED_NUMBER and not reading & present:
            unsupported.add(max(values, key=abs))
    return unsupported


def _entities(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    cleaned = (value.strip() for value in raw if isinstance(value, str))
    return tuple(dict.fromkeys(value for value in cleaned if value))[:MAX_ENTITIES]


def missing_knowledge_draft(ref: KnowledgeSignalRef, ordinal: int) -> MemorySignalDraft:
    return MemorySignalDraft(
        signal_ordinal=ordinal,
        signal_kind=ref.kind,
        subject=ref.subject,
        statement="",
        evidence_quote="",
        evidence_turn_ids=ref.turn_ids,
        audience_hint=None,
        entities=(),
        pii_findings=(),
    )


def run_signal_pass(
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    extractor: StructuredExtractor,
    *,
    timeout_s: float | None = None,
    policy: str | None = None,
    other_subjects: Sequence[str] = (),
) -> MemorySignalDraft | None:
    outcome = draft_or_drop(
        record, ref, ordinal, extractor, timeout_s=timeout_s, policy=policy, other_subjects=other_subjects
    )
    return outcome if isinstance(outcome, MemorySignalDraft) else None


def autopilot_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(AUTOPILOT_SWITCH))


def _word_key(word: str) -> str:
    return _NON_WORD.sub("", word.casefold())


def _keyed(text: str) -> tuple[list[str], list[int], list[str]]:
    words = text.split()
    positions = [i for i, word in enumerate(words) if _word_key(word)]
    return words, positions, [_word_key(words[i]) for i in positions]


def matched_span(quote: str, text: str) -> str | None:
    quote_keys = [key for key in map(_word_key, quote.split()) if key]
    words, positions, keys = _keyed(text)
    if not quote_keys or not keys:
        return None
    target = " ".join(quote_keys)
    size = len(quote_keys)
    blocks = SequenceMatcher(None, quote_keys, keys, autojunk=False).get_matching_blocks()
    best: tuple[float, int, int] | None = None
    for block in blocks[:-1]:
        start = max(0, block.b - block.a)
        window = keys[start : start + size]
        ratio = SequenceMatcher(None, target, " ".join(window), autojunk=False).ratio()
        if best is None or ratio > best[0]:
            best = (ratio, start, start + len(window) - 1)
    if best is None or best[0] < FUZZY_QUOTE_RATIO:
        return None
    return " ".join(words[positions[best[1]] : positions[best[2]] + 1])


def _user_turn_order(record: ConversationRecord, ref: KnowledgeSignalRef) -> list[int]:
    near = excerpt_indices(ref.turn_ids, len(record.messages))
    ordered = list(dict.fromkeys([*near, *range(len(record.messages))]))
    return [
        i
        for i in ordered
        if record.messages[i].role == "user"
        and not record.messages[i].by_agent
        and (record.messages[i].content or "").strip()
    ]


def _trimmed(text: str) -> str:
    collapsed = _collapse(text)
    if len(collapsed) <= MAX_FALLBACK_QUOTE_CHARS:
        return collapsed
    cut = collapsed[:MAX_FALLBACK_QUOTE_CHARS]
    return cut[: cut.rfind(" ")] if " " in cut else cut


def recovered_quote(record: ConversationRecord, ref: KnowledgeSignalRef, quote: str) -> tuple[str, int] | None:
    turns = _user_turn_order(record, ref)
    if len(quote.split()) >= MIN_EVIDENCE_WORDS:
        for index in turns:
            span = matched_span(quote, record.messages[index].content)
            if span:
                return span, index
    own = [i for i in ref.turn_ids if i in turns]
    if not own:
        return None
    return _trimmed(record.messages[own[0]].content), own[0]


def _ask(
    record: ConversationRecord,
    ordinal: int,
    extractor: StructuredExtractor,
    *,
    prompt: str,
    system: str,
    purpose: str,
    timeout_s: float | None,
) -> dict[str, Any]:
    try:
        with llm_context(
            workload="corporate_memory",
            purpose=purpose,
            subject_id=f"{record.source}/{record.thread_id}#{ordinal}",
        ):
            payload = extractor.extract_json(
                prompt=prompt,
                max_tokens=MAX_SIGNAL_RESPONSE_TOKENS,
                json_schema=SIGNAL_SCHEMA,
                schema_name="memory_signal",
                system=system,
                timeout_s=timeout_s,
            )
    except LLMError as exc:
        raise SignalPassError(f"signal pass failed for {record.source}/{record.thread_id}#{ordinal}") from exc
    if not isinstance(payload, dict):
        raise SignalPassError(
            f"signal pass returned {type(payload).__name__} for {record.source}/{record.thread_id}#{ordinal}"
        )
    return payload


def _statement(payload: dict[str, Any], *, keeps: bool) -> str:
    statement = payload.get("statement")
    statement = statement.strip() if isinstance(statement, str) else ""
    return statement if not keeps or _NON_WORD.sub("", statement) else ""


def _quote_problem(record: ConversationRecord, ref: KnowledgeSignalRef, quote: str) -> str | None:
    if not quote or len(quote.split()) < MIN_EVIDENCE_WORDS:
        return "quote_too_short"
    collapsed_quote = _collapse(quote)
    indices = excerpt_indices(ref.turn_ids, len(record.messages))
    quoted = [i for i in indices if collapsed_quote in _collapse(record.messages[i].content)]
    if not quoted:
        return "quote_not_in_excerpt"
    if ref.kind in USER_EVIDENCE_KINDS and not any(
        record.messages[i].role == "user" and not record.messages[i].by_agent for i in quoted
    ):
        return "quote_not_in_user_turn"
    return None


def draft_or_drop(
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    extractor: StructuredExtractor,
    *,
    timeout_s: float | None = None,
    policy: str | None = None,
    other_subjects: Sequence[str] = (),
) -> MemorySignalDraft | SignalDrop:
    excerpt = build_excerpt(record.messages, ref.turn_ids)
    if not excerpt.strip():
        return SignalDrop("empty_excerpt")
    prompt = build_signal_prompt(ref, excerpt, other_subjects)
    keeps = ref.kind in USER_EVIDENCE_KINDS and autopilot_on()
    payload = _ask(
        record,
        ordinal,
        extractor,
        prompt=prompt,
        system=system_prompt(policy),
        purpose="memory_signal",
        timeout_s=timeout_s,
    )
    statement = _statement(payload, keeps=keeps)
    if not statement and keeps:
        payload = _ask(
            record,
            ordinal,
            extractor,
            prompt=prompt,
            system=f"{system_prompt(policy)}\n\n{repair_instruction(ref.kind)}",
            purpose="memory_signal_repair",
            timeout_s=timeout_s,
        )
        statement = _statement(payload, keeps=keeps)
    if not statement:
        return SignalDrop("empty_statement")
    if len(statement) > MAX_STATEMENT_CHARS:
        return SignalDrop("statement_too_long")
    if unsupported_numbers(statement, excerpt):
        return SignalDrop("unsupported_number")
    quote = payload.get("evidence_quote")
    quote = quote.strip() if isinstance(quote, str) else ""
    turn_ids = ref.turn_ids
    problem = _quote_problem(record, ref, quote)
    if problem:
        recovered = recovered_quote(record, ref, quote) if keeps else None
        if recovered is None:
            return SignalDrop(problem)
        quote, turn = recovered
        turn_ids = tuple(sorted({*ref.turn_ids, turn}))
    audience = payload.get("audience_hint")
    return MemorySignalDraft(
        signal_ordinal=ordinal,
        signal_kind=ref.kind,
        subject=ref.subject,
        statement=redact_contact_details(statement),
        evidence_quote=redact_contact_details(quote),
        evidence_turn_ids=turn_ids,
        audience_hint=audience if audience in AUDIENCE_HINTS else FALLBACK_AUDIENCE,
        entities=_entities(payload.get("entities")),
        pii_findings=tuple(dict.fromkeys(find_contact_details(statement) + find_contact_details(quote))),
    )
