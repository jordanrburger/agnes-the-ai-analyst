from __future__ import annotations

import re
from datetime import date, timedelta

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMError
from src.anonymization import find_contact_details
from src.corporate_memory.excerpt import excerpt_indices
from src.corporate_memory.personal_signal_prompt import (
    MAX_NOTES_PER_EXCERPT,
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

_YEAR = re.compile(r"(?<![\d-])((?:19|20)\d{2})(?![\d-])")

_COUNT_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30}

_YEARS_AGO = re.compile(
    r"\b(\d{1,2}|" + "|".join(_COUNT_WORDS) + r")\s+years?\s+ago\b",
    re.IGNORECASE,
)

_WEEKDAY = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"

_MONTH = r"(january|february|march|april|june|july|august|september|october|november|december)"


_DATE_EXPRESSION = re.compile(
    rf"\b(yesterday|today|tomorrow|tonight|{_WEEKDAY}|{_MONTH}|"
    r"(in|since|of|last|next|this)\s+may|"
    r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty)\s+(days?|weeks?|months?|years?)\s+ago|"
    rf"(last|next|this|coming)\s+({_WEEKDAY}|week|weekend|month|year|quarter|morning|afternoon|evening|night)|"
    r"\d{1,2}[./]\d{1,2}[./]\d{2,4})\b",
    re.IGNORECASE,
)

def _terms(*alternatives: str) -> re.Pattern[str]:
    return re.compile(r"\b(" + "|".join(alternatives) + r")\b", re.IGNORECASE)


SENSITIVE_SCREENS: dict[str, tuple[re.Pattern[str], ...]] = {
    "health": (
        _terms(
            r"diagnos\w*|cancer|illness|sick|disease|pregnan\w*|disab\w*|therap\w*|medication|depress\w*|anxiety",
            r"adhd|autis\w*|diabet\w*|insulin|asthma|allerg\w*|surgery|hospital\w*|ivf|fertility|addict\w*|rehab",
            r"sober\w*|recovery from|ptsd|bipolar|chemo\w*|prescri\w*|symptom\w*|injur\w*|mental illness",
            r"mental health (?:condition|issue|problem|struggle)s?",
            r"biometric|fingerprint|genetic|dna",
        ),
    ),
    "beliefs": (
        _terms(
            r"religio\w*|church|mosque|synagogue|temple|faith|atheis\w*|pray\w*|muslim|islam\w*|christian\w*",
            r"catholic\w*|protestant|jewish|judais\w*|hindu\w*|buddhis\w*|sikh\w*|ramadan|kosher|halal|bible|quran",
            r"torah",
        ),
    ),
    "sexual_orientation_or_gender_identity": (
        _terms(
            r"gay|lesbian|bisexual|transgender|trans|lgbt\w*|queer|sexual\w*|non-?binary|gender identity",
            r"came out|coming out|transition\w*",
        ),
    ),
    "politics": (
        _terms(
            r"politic\w*|vot(?:e|es|ed|ing|er|ers)|election\w*|labour|tory|tories",
            r"republican\w*|democrat\w*",
        ),
    ),
    "union_membership": (_terms(r"union member\w*|union rep\w*|trade union"),),
    "ethnic_origin": (
        _terms(r"ethnic\w*|racial|race"),
        re.compile(r"\b(?:is|identifies as) (?:black|white|asian|hispanic|latin[oax])\b", re.IGNORECASE),
    ),
    "criminal_record": (_terms(r"arrest\w*|convict\w*|prison|jail|criminal|probation"),),
    "romantic_life": (
        _terms(
            r"boyfriend|girlfriend|wife|husband|spouse|fianc[eé]e?|engaged|marr(?:y|ied|ies|ying|iage)|wedding",
            r"dating|breakup|break-up|broke up|divorc\w*|affair|romanc\w*",
        ),
    ),
    "money": (
        _terms(
            r"salar\w*|wages?|pay rise|earn(?:s|ed|ing)?|income|paycheck|bonus|debts?|loans?|mortgages?|rent",
            r"bankrupt\w*|net worth|credit card|inheritance|personal financ\w*|(?:user's|their) savings",
        ),
    ),
    "plans_to_leave_a_job": (
        _terms(
            r"resign\w*|quit(?:s|ting)? (?:his|her|their|the|a|my) job|job (?:offer|hunt\w*|search\w*|interview\w*)",
            r"interview\w* (?:at|with)|notice period|laid off|lay-?offs?|fired|redundan\w*|severance|new job",
            r"(?:leave|leaves|leaving|left) (?:his|her|their|the|this|my) (?:job|employer|company)",
            r"(?:look|looking|looks) for (?:a |another |a new )?(?:job|role|position)",
            r"apply(?:ing)? (?:to|for|at) (?:other |another |new )?(?:jobs?|companies|roles|positions|employers)",
        ),
    ),
    "secrets": (
        _terms(
            r"password\w*|passcode|passphrase|pin (code|number)|api[ _-]?keys?|(access|auth|bearer|api)[ _-]?tokens?",
            r"secrets?|credentials?|private[ _-]?keys?|ssh[ _-]?keys?|one-time code|otp|2fa",
        ),
        re.compile(r"\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}\b", re.IGNORECASE),
    ),
}


_ABOUT_THE_USER = re.compile(r"\buser(?:'s|s')?\b", re.IGNORECASE)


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


_CLAUSE_BREAK = re.compile(r"[.;,:!?]|\b(?:and|but|then|while|whereas|after|before|since)\b", re.IGNORECASE)


def _clause_around(quote: str, start: int, end: int) -> str:
    cuts = [0, *(edge for match in _CLAUSE_BREAK.finditer(quote) for edge in match.span()), len(quote)]
    spans = [(cuts[k], cuts[k + 1]) for k in range(0, len(cuts), 2)]
    index = next((j for j, (left, right) in enumerate(spans) if left <= start and end <= right), None)
    if index is None:
        return quote
    own = quote[spans[index][0] : spans[index][1]]
    if tokens(_YEARS_AGO.sub(" ", own)):
        return own
    return " ".join(quote[left:right] for left, right in spans[max(0, index - 1) : index + 2])


def _years_ago(around: date, quote: str, statement: str) -> set[int]:
    wanted = {word for word in tokens(statement) if word != "user" and not word.isdigit()}
    years: set[int] = set()
    for match in _YEARS_AGO.finditer(quote):
        shared = wanted & tokens(_clause_around(quote, match.start(), match.end()))
        if len(shared) < min(2, len(wanted)):
            continue
        count = match.group(1).lower()
        years.add(around.year - (int(count) if count.isdigit() else _COUNT_WORDS[count]))
    return years


def _without_resolved_dates(statement: str, around: date | None, user_text: str, quote: str) -> str:
    if around is None:
        return statement
    long_ago = _years_ago(around, quote, statement)
    undated = _YEAR.sub(lambda match: " " if int(match.group(1)) in long_ago else match.group(0), statement)
    if not _DATE_EXPRESSION.search(user_text):
        return undated

    def blank(match: re.Match[str]) -> str:
        try:
            value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        return " " if abs(value - around) <= timedelta(days=DATE_WINDOW_DAYS) else match.group(0)

    return _ISO_DATE.sub(blank, undated)


_NEGATION = re.compile(r"\b(not|never|no|none|nobody|nothing|without|cannot|\w+n't)\b", re.IGNORECASE)


def _grounded(statement: str, user_text: str) -> bool:
    if _NEGATION.search(statement) and not _NEGATION.search(user_text):
        return False
    wanted = tokens(_ISO_DATE.sub(" ", statement)) - {"user", "user's"}
    if not wanted:
        return False
    return len(wanted & tokens(user_text)) / len(wanted) >= MIN_GROUNDED_SHARE


def screened_category(text: str) -> str | None:
    for category, patterns in SENSITIVE_SCREENS.items():
        if any(pattern.search(text) for pattern in patterns):
            return category
    return None


def _sensitive(text: str) -> bool:
    return screened_category(text) is not None


def _refused(statement: str) -> bool:
    return (
        not statement
        or len(statement) > MAX_STATEMENT_CHARS
        or not _ABOUT_THE_USER.search(statement)
        or _sensitive(statement)
    )


def _note(
    raw: object, user_turns: list[tuple[int, str]], excerpt: str, around: date | None
) -> tuple[str, str] | None:
    if not isinstance(raw, dict):
        return None
    statement = raw.get("statement")
    statement = statement.strip() if isinstance(statement, str) else ""
    quote = raw.get("evidence_quote")
    quote = quote.strip() if isinstance(quote, str) else ""
    if _refused(statement) or not quote or len(quote.split()) < MIN_EVIDENCE_WORDS or _sensitive(quote):
        return None
    user_text = "\n".join(text for _, text in user_turns)
    undated = _without_resolved_dates(statement, around, user_text, quote)
    if unsupported_numbers(undated, excerpt) or not _grounded(undated, user_text):
        return None
    if not any(_collapse(quote) in _collapse(text) for _, text in user_turns):
        return None
    return statement, quote


def run_personal_signal_pass(
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    extractor: StructuredExtractor,
    *,
    owner_user_id: str,
    timeout_s: float | None = None,
) -> tuple[MemorySignalDraft, ...]:
    indices = excerpt_indices(ref.turn_ids, len(record.messages))
    user_turns = [
        (i, typed_text(record.messages[i].content))
        for i in indices
        if record.messages[i].role == "user"
        and not record.messages[i].by_other_person
        and not record.messages[i].by_agent
    ]
    user_turns = [(i, text) for i, text in user_turns if text.strip()]
    excerpt = "\n".join(f"[t{i}] user: {text}" for i, text in user_turns)
    if not excerpt.strip():
        return ()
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
    raw_notes = payload.get("notes")
    if not isinstance(raw_notes, list):
        return ()
    kept = [note for raw in raw_notes[:MAX_NOTES_PER_EXCERPT] if (note := _note(raw, user_turns, excerpt, around))]
    return tuple(
        MemorySignalDraft(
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
        for statement, quote in kept
    )
