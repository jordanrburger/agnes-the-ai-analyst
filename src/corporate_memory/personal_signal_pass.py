from __future__ import annotations

import re
from datetime import date, timedelta

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMError
from src.anonymization import find_contact_details
from src.corporate_memory.excerpt import build_excerpt, excerpt_indices
from src.corporate_memory.personal_signal_prompt import (
    PERSONAL_SIGNAL_SCHEMA,
    build_personal_prompt,
    personal_system_prompt,
)
from src.corporate_memory.retrieval import tokens
from src.corporate_memory.signal_pass import (
    MAX_SIGNAL_RESPONSE_TOKENS,
    MAX_STATEMENT_CHARS,
    MIN_EVIDENCE_WORDS,
    MemorySignalDraft,
    SignalPassError,
    _collapse,
    unsupported_numbers,
)
from src.observability.llm_context import llm_context
from src.session_analysis.record import ConversationRecord
from src.session_analysis.signals import KnowledgeSignalRef

DATE_WINDOW_DAYS = 400

MIN_GROUNDED_SHARE = 0.6

_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")

_WEEKDAY = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"

_MONTH = r"(january|february|march|april|june|july|august|september|october|november|december)"

_DATE_EXPRESSION = re.compile(
    rf"\b(yesterday|today|tomorrow|tonight|{_WEEKDAY}|{_MONTH}|"
    r"(in|since|of|last|next|this)\s+may|"
    r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten)\s+(days?|weeks?|months?|years?)\s+ago|"
    rf"(last|next|this|coming)\s+({_WEEKDAY}|week|weekend|month|year|quarter|morning|afternoon|evening|night)|"
    r"\d{1,2}[./]\d{1,2}[./]\d{2,4})\b",
    re.IGNORECASE,
)

_SPECIAL_CATEGORY = re.compile(
    r"\b(diagnos\w*|cancer|illness|sick|disease|pregnan\w*|disab\w*|therap\w*|medication|depress\w*|"
    r"religio\w*|church|mosque|synagogue|faith|atheis\w*|gay|lesbian|bisexual|transgender|lgbt\w*|queer|sexual\w*|"
    r"political party|votes? for|union member\w*|trade union|biometric|fingerprint|genetic|dna)\b",
    re.IGNORECASE,
)


MAX_TYPED_PARAGRAPH_CHARS = 600

MAX_TYPED_TURN_CHARS = 4000

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")

_HARNESS_SPAN = re.compile(
    r"<(system-reminder|local-command-stdout|local-command-stderr|bash-stdout|bash-stderr|bash-input|"
    r"command-name|command-message|command-args|command-contents|user-prompt-submit-hook)\b[^>]*>"
    r".*?(</\1\s*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)


def _closes(line: str, fence: str) -> bool:
    match = _FENCE.match(line)
    if match is None:
        return False
    marker = match.group(1)
    return marker[0] == fence[0] and len(marker) >= len(fence) and not line.strip()[len(marker) :].strip()


def typed_text(content: str) -> str:
    typed = _HARNESS_SPAN.sub("\n", content or "")
    if len(typed) > MAX_TYPED_TURN_CHARS:
        return ""
    kept: list[str] = []
    fence: str | None = None
    for line in typed.splitlines():
        if fence is not None:
            if _closes(line, fence):
                fence = None
            continue
        opening = _FENCE.match(line)
        if opening is not None:
            fence = opening.group(1)
            continue
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    paragraphs = "\n".join(kept).split("\n\n")
    return "\n\n".join(p for p in paragraphs if len(p) <= MAX_TYPED_PARAGRAPH_CHARS)


def _conversation_date(record: ConversationRecord) -> date | None:
    moment = record.conversation_end or record.conversation_start
    return moment.date() if moment is not None else None


def _without_resolved_dates(statement: str, around: date | None, user_text: str) -> str:
    if around is None or not _DATE_EXPRESSION.search(user_text):
        return statement

    def blank(match: re.Match[str]) -> str:
        try:
            value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        return " " if abs(value - around) <= timedelta(days=DATE_WINDOW_DAYS) else match.group(0)

    return _ISO_DATE.sub(blank, statement)


_NEGATION = re.compile(r"\b(not|never|no|none|nobody|nothing|without|cannot|\w+n't)\b", re.IGNORECASE)


def _grounded(statement: str, user_text: str) -> bool:
    if _NEGATION.search(statement) and not _NEGATION.search(user_text):
        return False
    wanted = tokens(_ISO_DATE.sub(" ", statement)) - {"user", "user's"}
    if not wanted:
        return False
    return len(wanted & tokens(user_text)) / len(wanted) >= MIN_GROUNDED_SHARE


def run_personal_signal_pass(
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    extractor: StructuredExtractor,
    *,
    owner_user_id: str,
    timeout_s: float | None = None,
) -> MemorySignalDraft | None:
    indices = excerpt_indices(ref.turn_ids, len(record.messages))
    user_turns = [
        (i, typed_text(record.messages[i].content))
        for i in indices
        if record.messages[i].role == "user" and not record.messages[i].by_other_person
    ]
    user_turns = [(i, text) for i, text in user_turns if text.strip()]
    excerpt = "\n".join(f"[t{i}] user: {text}" for i, text in user_turns)
    if not excerpt.strip():
        return None
    around = _conversation_date(record)
    try:
        with llm_context(
            workload="corporate_memory",
            purpose="personal_signal_pass",
            subject_id=f"{record.source}/{record.thread_id}#{ordinal}",
        ):
            payload = extractor.extract_json(
                prompt=build_personal_prompt(ref, excerpt, around),
                max_tokens=MAX_SIGNAL_RESPONSE_TOKENS,
                json_schema=PERSONAL_SIGNAL_SCHEMA,
                schema_name="personal_signal",
                system=personal_system_prompt(),
                timeout_s=timeout_s,
            )
    except LLMError as exc:
        raise SignalPassError(f"personal pass failed for {record.source}/{record.thread_id}#{ordinal}") from exc
    if not isinstance(payload, dict):
        raise SignalPassError(f"personal pass returned {type(payload).__name__}")

    statement = payload.get("statement")
    statement = statement.strip() if isinstance(statement, str) else ""
    if not statement or len(statement) > MAX_STATEMENT_CHARS or _SPECIAL_CATEGORY.search(statement):
        return None
    user_text = "\n".join(text for _, text in user_turns)
    if unsupported_numbers(_without_resolved_dates(statement, around, user_text), excerpt):
        return None
    if not _grounded(statement, user_text):
        return None
    quote = payload.get("evidence_quote")
    quote = quote.strip() if isinstance(quote, str) else ""
    if not quote or len(quote.split()) < MIN_EVIDENCE_WORDS:
        return None
    if not any(_collapse(quote) in _collapse(text) for _, text in user_turns):
        return None
    return MemorySignalDraft(
        signal_ordinal=ordinal,
        signal_kind=ref.kind,
        subject=ref.subject,
        statement=statement,
        evidence_quote=quote,
        evidence_turn_ids=ref.turn_ids,
        audience_hint="personal",
        entities=(),
        pii_findings=tuple(dict.fromkeys(find_contact_details(statement) + find_contact_details(quote))),
        owner_user_id=owner_user_id,
    )
