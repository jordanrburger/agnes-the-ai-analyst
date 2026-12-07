"""Facets computable without an LLM.

Everything here is cheap, deterministic and reproducible, so it is computed
for EVERY conversation — including ones the LLM step later skips or fails on.
That matters: a conversation whose LLM call errored still contributes tool
statistics and flow signals to the aggregate rather than vanishing from it.
"""

from __future__ import annotations

import ipaddress
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit

from src.session_analysis.record import ConversationRecord, ToolResult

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
    select = _SELECT_RE.search(text)
    return select is not None and _FROM_RE.search(text, select.end()) is not None


def _has_line_leading_import(text: str) -> bool:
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


_PROBE_MAX_CHARS = 100
_PROBE_ECHO_MAX_WORDS = 4
_PROBE_GREETING = (
    r"(?:hi|hello|hey|hiya|howdy|yo|greetings|good (?:morning|afternoon|evening|day)"
    r"|ahoj|čau|cau|nazdar|dobrý den|dobry den|hallo|hola|bonjour|ciao)"
)
_PROBE_CONNECTIVITY = (
    r"(?:(?:are|r) (?:you|u) (?:there|alive|awake|online|working|up|ok)"
    r"|(?:you|u) there|any(?:one|body) (?:there|home)"
    r"|(?:is|does) (?:this|it) (?:work|working|on)|can you (?:hear|see|read) me"
    r"|(?:just )?(?:a )?test(?:ing)?(?: (?:test(?:ing)?|\d+))*|this is (?:just )?a test|ping)"
)
_PROBE_ECHO = (
    r"(?:please )?(?:reply|respond)(?: back)? (?:with|by saying) (?:exactly|only|just)"
    r"(?: the (?:word|words|text|string|number|phrase))?[: ]+(?P<payload>.+)"
)
_PROBE_RE = re.compile(
    rf"(?:{_PROBE_GREETING}(?: [^\W\d_]+)?"
    rf"|(?:{_PROBE_GREETING}[ ,]+)?{_PROBE_CONNECTIVITY}"
    rf"|{_PROBE_ECHO})"
)
_PROBE_PUNCTUATION_RE = re.compile(r"[!?.…,;:]+$")


def _normalise_probe_text(text: str) -> str:
    collapsed = " ".join(text.split()).strip().strip("\"'`“”‘’").strip()
    return _PROBE_PUNCTUATION_RE.sub("", collapsed.lower()).strip()


def is_probe(record: ConversationRecord) -> bool:
    if record.tool_call_count or record.tool_names:
        return False
    if record.run_stopped or record.has_error:
        return False
    if record.explicit_feedback_rating is not None or record.external_outcome_rating is not None:
        return False
    if any(m.role not in ("user", "assistant") for m in record.messages):
        return False
    user_messages = [m for m in record.messages if m.role == "user"]
    if len(user_messages) != 1:
        return False
    raw = user_messages[0].content
    if len(raw.strip()) > _PROBE_MAX_CHARS:
        return False
    match = _PROBE_RE.fullmatch(_normalise_probe_text(raw))
    if match is None:
        return False
    payload = match.group("payload")
    if payload is None:
        return True
    return len(payload.split()) <= _PROBE_ECHO_MAX_WORDS and not any(c in payload for c in ":?")


@dataclass(frozen=True)
class DeterministicFacets:
    conversation_language: str
    contains_code: bool
    tools_used: tuple[str, ...]
    tool_count_by_name: dict[str, int]
    tool_error_count: int
    tool_error_count_by_name: dict[str, int]
    last_message_role: str | None
    assistant_responded_after_last_tool: bool
    final_assistant_message_complete: bool
    is_very_short_conversation: bool
    is_very_long_conversation: bool
    abandonment_risk_score: float
    failure_signatures: dict[str, tuple[str, ...]]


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


_TOOLS_WAITING_FOR_A_PERSON = frozenset({"AskUserQuestion"})


def _ended_without_a_reply(record: ConversationRecord) -> bool:
    last = record.messages[-1]
    return (
        record.source == "chat"
        and not record.unattended
        and last.role == "assistant"
        and not last.content.strip()
        and bool(record.last_turn_tool_names)
        and record.last_turn_tool_names[-1] not in _TOOLS_WAITING_FOR_A_PERSON
    )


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
        responded_after_tool = last.role != "tool" and not _ended_without_a_reply(record)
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
        tool_error_count_by_name=dict(record.tool_error_count_by_name or {}),
        last_message_role=last_role,
        assistant_responded_after_last_tool=responded_after_tool,
        final_assistant_message_complete=final_complete,
        is_very_short_conversation=very_short,
        is_very_long_conversation=very_long,
        abandonment_risk_score=abandonment,
        failure_signatures=failure_signatures(record),
    )


FAILURE_SIGNATURES: tuple[tuple[str, bool], ...] = (
    ("unattended_denied", True),
    ("unpaired_tool_call", True),
    ("not_declared_read_only", True),
    ("upload_missing", True),
    ("source_401", True),
    ("foreign_link_host", True),
    ("claimed_no_tool", False),
    ("source_not_connected", False),
    ("egress_denied", False),
)
FILING_SIGNATURES: tuple[str, ...] = tuple(code for code, files in FAILURE_SIGNATURES if files)

_TOOL_OUTPUT_SIGNATURES: dict[str, re.Pattern[str]] = {
    "unattended_denied": re.compile(r"needs a human to approve it,? and this session has no interactive client"),
    "unpaired_tool_call": re.compile(r"cannot be uniquely paired with its registered execution"),
    "not_declared_read_only": re.compile(r"is not declared read-only, so it can change state"),
    "upload_missing": re.compile(r"\buploads/[^\n]*?: No such file or directory"),
    "source_401": re.compile(
        r"(?:your sign-in for this source was|the source) rejected (?:the shared credential )?\(HTTP 401\)"
    ),
    "source_not_connected": re.compile(
        r"You are not connected to (?:'[^'\n]{1,200}'|\"[^\"\n]{1,200}\")\. (?:Open|Run) "
    ),
    "egress_denied": re.compile(r"is not in the (?:Agnes )?egress allowlist|\Aegress denied: "),
}
_MISSING_FILE_RE = re.compile(r"\A(?:<tool_use_error>)?(?:Error calling tool \(Read\): )?File does not exist\b")
_LINK_HOST_RE = re.compile(r"\bhttps?://([A-Za-z0-9.:\[\]-]+)(/[^\s?#)\]>\"'`]*)?", re.IGNORECASE)
_LOCAL_OAUTH_CALLBACK_RE = re.compile(r"/(?:[\w-]+/)?(?:o?auth2?[_-]?)?(?:callback|redirect)/?", re.IGNORECASE)
_NO_TOOL_RE = re.compile(
    r"\b(?:"
    r"I (?:don't|do not|don’t) (?:have|see) (?:a|an|any|the) (?:[\w-]+ ){0,3}tools?\b"
    r"|I have no (?:[\w-]+ ){0,2}tools?\b"
    r"|I (?:don't|do not|don’t) have access to (?:a|an|any|the) (?:[\w-]+ ){0,3}tools?\b"
    r"|(?:there is|there's|there’s) no (?:[\w-]+ ){0,2}tool\b"
    r"|no (?:such )?tool (?:is )?(?:available|exists|here)\b"
    r"|tools? (?:is|are|isn't|aren't) (?:not )?available (?:to me|here|on this deployment)\b"
    r"|nemám (?:k dispozici |přístup k )?(?:žádný |žádné )?(?:\w+ )?nástroj"
    r"|(?:žádný|neexistuje) (?:\w+ ){0,3}nástroj"
    r"|nevidím (?:\w+ )?nástroj"
    r"|nástroj\w* (?:[\w-]+ ){0,4}(?:není|nejsou) (?:k dispozici|dostupn)"
    r"|nástroj\w* (?:[\w-]+ ){0,4}v mém seznamu (?:není|nejsou)"
    r"|none of (?:my|the) (?:[\w-]+ ){0,2}tools? (?:(?:is|are) (?:able|available|enabled|connected)|can|could"
    r"|lets?|allows?|supports?|handles?|touch(?:es)?|covers?|reach(?:es)?|does|do|offers?|provides?|works?)\b"
    r"|(?:can't|cannot|can’t) open (?:that|this|the) link from here\b"
    r")",
    re.IGNORECASE,
)
_TOOL_SEARCH = "ToolSearch"


def _matches(code: str, result: ToolResult) -> bool:
    if _TOOL_OUTPUT_SIGNATURES[code].search(result.output):
        return True
    return code == "upload_missing" and "uploads/" in result.input and bool(_MISSING_FILE_RE.match(result.output))


def _foreign_host(host: str, public_host: str | None) -> bool:
    if public_host and host == public_host.lower():
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return address.is_private or address.is_loopback or address.is_link_local


def _link_hosts(text: str) -> set[str]:
    hosts: set[str] = set()
    for match in _LINK_HOST_RE.finditer(text):
        try:
            host = urlsplit(f"http://{match.group(1)}").hostname
        except ValueError:
            continue
        if host and not _local_oauth_callback(host.lower(), match.group(2) or ""):
            hosts.add(host.lower())
    return hosts


def _local_oauth_callback(host: str, path: str) -> bool:
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                return False
        except ValueError:
            return False
    return bool(_LOCAL_OAUTH_CALLBACK_RE.fullmatch(path))


def _has_foreign_link(record: ConversationRecord) -> bool:
    return any(
        _foreign_host(host, record.public_host)
        for message in record.messages
        if message.role == "assistant"
        for host in _link_hosts(message.content)
    )


def _claims_no_tool(record: ConversationRecord, explained_turns: set[str]) -> bool:
    searched = {result.turn_id for result in record.tool_results if result.tool_name == _TOOL_SEARCH}
    skipped = searched | explained_turns
    return any(
        message.role == "assistant" and message.turn_id not in skipped and _NO_TOOL_RE.search(message.content)
        for message in record.messages
    )


def failure_signatures(record: ConversationRecord) -> dict[str, tuple[str, ...]]:
    found: dict[str, set[str]] = {}
    explained_turns: set[str] = set()
    for result in record.tool_results:
        for code in _TOOL_OUTPUT_SIGNATURES:
            if _matches(code, result):
                found.setdefault(code, set()).add(result.tool_name)
                explained_turns.add(result.turn_id)
    if record.source == "chat" and _has_foreign_link(record):
        found.setdefault("foreign_link_host", set())
    if record.source == "chat" and _claims_no_tool(record, explained_turns):
        found.setdefault("claimed_no_tool", set())
    return {code: tuple(sorted(found[code])) for code, _files in FAILURE_SIGNATURES if code in found}
