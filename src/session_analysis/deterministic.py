"""Facets computable without an LLM.

Everything here is cheap, deterministic and reproducible, so it is computed
for EVERY conversation — including ones the LLM step later skips or fails on.
That matters: a conversation whose LLM call errored still contributes tool
statistics and flow signals to the aggregate rather than vanishing from it.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from src.session_analysis.record import ConversationRecord

#: Regexes that indicate the conversation carries code or a query. Deliberately
#: coarse — the facet answers "is this a code-shaped conversation", not "what
#: language is this". Each is anchored enough not to fire on ordinary prose:
#: bare "import" or a lone "{" matched far too much in practice.
_CODE_PATTERNS = (
    re.compile(r"\bdef\s+\w+\s*\(", re.IGNORECASE),
    re.compile(r"\bfunction\s+\w+\s*\("),
    # Written as a repeat count, not three literal backticks: this file is
    # markdown, and a literal fence inside a fenced block truncates it.
    re.compile(r"`{3}"),
)

_SELECT_RE = re.compile(r"\bSELECT\b", re.IGNORECASE)
_FROM_RE = re.compile(r"\bFROM\b", re.IGNORECASE)
_IMPORT_KEYWORD_RE = re.compile(r"(?:import|from)(?=\s+\w)", re.IGNORECASE)


def _has_select_from(text: str) -> bool:
    """True when ``text`` holds a word-bounded ``SELECT`` with a word-bounded
    ``FROM`` after it, across newlines, case-insensitively.

    Equivalent to ``\\bSELECT\\b.+?\\bFROM\\b`` (DOTALL), without its quadratic
    worst case. One pair is enough, and the FIRST ``SELECT`` is the best
    candidate: any ``FROM`` that follows a later ``SELECT`` also follows it.
    The pattern's ``.+?`` wants at least one character between the two words,
    which is automatic: ``SELECT`` ends in a word character, so a word boundary
    after it means the next character is not one, and ``FROM`` starts with one.
    """
    select = _SELECT_RE.search(text)
    return select is not None and _FROM_RE.search(text, select.end()) is not None


def _has_line_leading_import(text: str) -> bool:
    """True when some line starts (after optional whitespace, which may itself
    span newlines) with ``import``/``from`` followed by whitespace and a word.

    Equivalent to ``^\\s*(?:import|from)\\s+\\w+`` (MULTILINE), without its
    quadratic worst case. Instead of trying every line start, find each keyword
    and look BACKWARD over the whitespace run that precedes it: the keyword is
    line-leading exactly when that run reaches the start of the text or contains
    a newline (``^`` matches only right after ``\\n``). Each keyword's run ends at
    a non-whitespace character, so two runs never overlap and the walk is linear.
    The ``\\s+\\w`` tail is a lookahead so matches never consume each other: a
    line-leading keyword inside another keyword's tail is still visited.
    """
    for keyword in _IMPORT_KEYWORD_RE.finditer(text):
        end = keyword.start()
        start = end
        while start > 0 and text[start - 1].isspace():
            start -= 1
        if start == 0 or "\n" in text[start:end]:
            return True
    return False


#: A final assistant message ending like this reads as truncated rather than
#: finished. Split in two because they need different matching: a dangling
#: PUNCTUATION mark is a character at the end of the string, while a dangling
#: WORD has to match on a word boundary — a plain suffix test flags "error"
#: for ending in "or" and "breathe" for ending in "the".
_INCOMPLETE_PUNCTUATION = frozenset({",", ":", ";", "-"})
_INCOMPLETE_WORDS = frozenset(
    {
        "and",
        "or",
        "but",
        "the",
        "to",
        "by",
        "with",
        "for",
    }
)

#: Turn-count thresholds for the abandonment heuristics.
_VERY_SHORT_TURNS = 2
_VERY_LONG_TURNS = 20


@dataclass(frozen=True)
class DeterministicFacets:
    conversation_language: str
    contains_code: bool
    tools_used: tuple[str, ...]
    tool_count_by_name: dict[str, int]
    tool_error_count: int
    last_message_role: str | None
    assistant_responded_after_last_tool: bool
    final_assistant_message_complete: bool
    is_very_short_conversation: bool
    is_very_long_conversation: bool
    abandonment_risk_score: float


def _detect_language(text: str) -> str | None:
    """ISO code for ``text``, or None when detection is unavailable.

    ``langdetect`` ships in the optional ``session-analysis`` extra, which the
    published image does NOT install — absent it, or on any detection failure
    (the library raises for short or symbol-only input), the caller falls back
    to ``"und"``. Patched wholesale in tests, so keep the signature stable.

    ``DetectorFactory.seed`` is pinned because ``langdetect`` samples
    randomly: without a seed the SAME transcript can detect as different
    languages across runs, so a re-extraction (a new turn, a prompt-version
    backfill) would silently change a stored facet with no input change. The
    library documents exactly this assignment as the way to make detection
    deterministic; it is a class attribute the singleton factory reads, so
    setting it before every call is both cheap and order-independent.
    """
    if not text.strip():
        return None
    try:
        from langdetect import DetectorFactory, detect  # type: ignore[import-not-found]
    except Exception:
        return None
    DetectorFactory.seed = 0
    try:
        return str(detect(text[:1000]))
    except Exception:
        return None


def _contains_code(text: str) -> bool:
    return (
        _has_select_from(text)
        or _has_line_leading_import(text)
        or any(pattern.search(text) for pattern in _CODE_PATTERNS)
    )


def _final_message_complete(content: str) -> bool:
    """Heuristic: does the last assistant message read as finished?

    A truncated generation almost always stops mid-clause, so the tail token
    is a surprisingly good signal. False negatives (a legitimate message
    ending in a colon before a code block) are acceptable — this facet feeds
    an aggregate, not a per-conversation verdict.
    """
    stripped = content.strip()
    if not stripped:
        return False
    if stripped[-1] in ".!?)]}\"'`":
        return True
    # Compare the last WORD, not a suffix. `.endswith("or")` also matches
    # "error", and `.endswith("the")` matches "breathe" — so a finished reply
    # like "That returned an error" was being reported as truncated. The
    # punctuation-only tails ("," ":" ";" "-") are still suffix matches,
    # because they are characters rather than words.
    lowered = stripped.lower()
    if lowered[-1] in _INCOMPLETE_PUNCTUATION:
        return False
    last_word = re.split(r"[^\w']+", lowered)[-1] if lowered else ""
    return last_word not in _INCOMPLETE_WORDS


def compute_deterministic(record: ConversationRecord) -> DeterministicFacets:
    """Every non-LLM facet for one conversation."""
    counts = Counter(record.tool_names)

    last_role: str | None = None
    responded_after_tool = True
    final_complete = True
    if record.messages:
        last = record.messages[-1]
        last_role = last.role
        # "Ended on a tool result with no assistant message after it" is the
        # signature of a run that died mid-flight.
        responded_after_tool = last.role != "tool"
        if last.role == "assistant":
            final_complete = _final_message_complete(last.content)

    very_short = record.turn_count <= _VERY_SHORT_TURNS and record.tool_call_count == 0
    very_long = record.turn_count >= _VERY_LONG_TURNS
    if very_short:
        abandonment = 0.7
    elif very_long:
        abandonment = 0.5
    else:
        abandonment = 0.0

    return DeterministicFacets(
        conversation_language=_detect_language(record.transcript) or "und",
        contains_code=_contains_code(record.transcript),
        tools_used=tuple(sorted(counts)),
        tool_count_by_name=dict(counts),
        tool_error_count=record.tool_error_count,
        last_message_role=last_role,
        assistant_responded_after_last_tool=responded_after_tool,
        final_assistant_message_complete=final_complete,
        is_very_short_conversation=very_short,
        is_very_long_conversation=very_long,
        abandonment_risk_score=abandonment,
    )
