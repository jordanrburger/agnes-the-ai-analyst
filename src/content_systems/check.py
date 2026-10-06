from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from src.artifacts.builder import make_markdown
from src.content_systems.schema import content_kind

CHECKER_VERSION = 1
MAX_INPUT_CHARS = 200_000
MAX_FINDINGS = 200
SOURCE_NOTE = "Markdown source checked. This is not a verdict on the published artifact."

_MARKER_RE = re.compile(r"^<!--\s*cs:([A-Za-z0-9_-]{1,64})\s*-->$")
_WORD_RE = re.compile(r"\w+(?:'\w+)*")
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "＇": "'", "`": "'"})
_INLINE_TEXT_TYPES = frozenset({"text", "softbreak", "hardbreak"})


class DraftTooLarge(ValueError):
    code = "content_system_too_large"


class WrongContentKind(ValueError):
    code = "content_system_wrong_kind"


@dataclass
class _Unit:
    line: int
    words: list[str]


@dataclass
class _Heading:
    position: int
    line: int
    text: str


@dataclass
class _Start:
    section_id: str
    position: int
    line: int
    by_title: bool
    heading_position: int | None = None


@dataclass
class _Draft:
    units: list[tuple[int, _Unit]] = field(default_factory=list)
    headings: list[_Heading] = field(default_factory=list)
    markers: list[tuple[int, int, str]] = field(default_factory=list)
    heading_units: list[_Unit] = field(default_factory=list)


def fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_APOSTROPHES).casefold()


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(fold(text))


def _title_key(text: str) -> str:
    return " ".join(fold(text).split())


def _inline_text(token: Any) -> str:
    parts: list[str] = []
    for child in token.children or []:
        if child.type in _INLINE_TEXT_TYPES:
            parts.append(" " if child.type != "text" else child.content)
    return "".join(parts)


def _line(token: Any, fallback: int) -> int:
    return token.map[0] + 1 if token.map else fallback


def _parse(markdown: str) -> _Draft:
    draft = _Draft()
    tokens = make_markdown().parse(markdown)
    quote_depth = 0
    last_line = 1
    position = 0
    i = 0
    while i < len(tokens):
        token = tokens[i]
        last_line = _line(token, last_line)
        position += 1
        if token.type == "blockquote_open":
            quote_depth += 1
        elif token.type == "blockquote_close":
            quote_depth -= 1
        elif token.type == "html_block" and quote_depth == 0:
            match = _MARKER_RE.match(token.content.strip())
            if match:
                draft.markers.append((position, last_line, match[1]))
        elif token.type == "heading_open" and quote_depth == 0 and i + 1 < len(tokens):
            text = _inline_text(tokens[i + 1])
            draft.headings.append(_Heading(position, last_line, text))
            words = _words(text)
            if words:
                draft.heading_units.append(_Unit(last_line, words))
            i += 3
            continue
        elif token.type == "inline":
            words = _words(_inline_text(token))
            if words:
                draft.units.append((position, _Unit(last_line, words)))
        i += 1
    return draft


def _finding(code: str, severity: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, "message": message, **{k: v for k, v in extra.items() if v is not None}}


def _starts(payload: dict, draft: _Draft, findings: list[dict], ambiguous: set[str]) -> list[_Start]:
    known = {s["id"] for s in payload["sections"]}
    starts: dict[str, _Start] = {}
    for position, line, section_id in draft.markers:
        if section_id not in known:
            findings.append(
                _finding("unknown_marker", "warning", f"The marker cs:{section_id} names no section.", line=line)
            )
        elif section_id in starts:
            findings.append(
                _finding(
                    "duplicate_marker",
                    "error",
                    f"The marker cs:{section_id} appears more than once; only the first counts.",
                    section=section_id,
                    line=line,
                )
            )
        else:
            starts[section_id] = _Start(section_id, position, line, by_title=False)
    marker_positions = sorted(s.position for s in starts.values())
    unit_positions = [p for p, _ in draft.units]
    claimed: set[int] = set()
    for start in starts.values():
        following = next((h for h in draft.headings if h.position > start.position), None)
        if following is None:
            continue
        between_units = any(start.position < p < following.position for p in unit_positions)
        between_markers = any(start.position < p < following.position for p in marker_positions)
        if not between_units and not between_markers:
            start.heading_position = following.position
            claimed.add(following.position)
    for section in payload["sections"]:
        if section["id"] in starts:
            continue
        key = _title_key(section["title"])
        matches = [h for h in draft.headings if h.position not in claimed and _title_key(h.text) == key]
        if len(matches) > 1:
            ambiguous.add(section["id"])
            findings.append(
                _finding(
                    "ambiguous_title",
                    "warning",
                    f"More than one heading reads “{section['title']}”; add the marker cs:{section['id']}.",
                    section=section["id"],
                    line=matches[1].line,
                )
            )
        elif matches:
            heading = matches[0]
            claimed.add(heading.position)
            starts[section["id"]] = _Start(
                section["id"], heading.position, heading.line, by_title=True, heading_position=heading.position
            )
    return sorted(starts.values(), key=lambda s: s.position)


def _applies(section: dict, variant: str | None, has_earlier_version: bool | None) -> str:
    if section.get("variant") and section["variant"] != variant:
        return "no"
    presence = section["presence"]
    if presence == "required":
        return "yes"
    if presence == "when-earlier-version":
        if has_earlier_version is None:
            return "unknown"
        return "yes" if has_earlier_version else "no"
    return "no"


def _count(units: list[_Unit]) -> int:
    return sum(len(u.words) for u in units)


def _phrase_hits(phrase: str, units: list[_Unit]) -> tuple[int, int | None]:
    needle = _words(phrase)
    if not needle:
        return 0, None
    size = len(needle)
    hits = 0
    first: int | None = None
    for unit in units:
        words = unit.words
        for i in range(len(words) - size + 1):
            if words[i] == needle[0] and words[i : i + size] == needle:
                hits += 1
                if first is None:
                    first = unit.line
    return hits, first


def check(
    payload: dict,
    markdown: str,
    *,
    ref: str,
    digest: str,
    variant: str | None = None,
    has_earlier_version: bool | None = None,
) -> dict[str, Any]:
    if content_kind(payload) == "style":
        raise WrongContentKind("this is a writing style; it has no structure to check")
    if len(markdown) > MAX_INPUT_CHARS:
        raise DraftTooLarge(f"the draft is longer than {MAX_INPUT_CHARS} characters")
    draft = _parse(markdown)
    findings: list[dict[str, Any]] = []
    ambiguous: set[str] = set()
    starts = _starts(payload, draft, findings, ambiguous)
    sections = {s["id"]: s for s in payload["sections"]}
    order = [s["id"] for s in payload["sections"]]
    boundaries = [s.position for s in starts] + [float("inf")]
    lead_end = starts[0].position if starts else float("inf")
    lead_units = [u for p, u in draft.units if p < lead_end]
    body: dict[str, list[_Unit]] = {}
    for start, end in zip(starts, boundaries[1:], strict=False):
        body[start.section_id] = [u for p, u in draft.units if start.position < p < end and p != start.heading_position]
    presence_unknown = False
    for section_id in order:
        section = sections[section_id]
        if section_id in body or section_id in ambiguous:
            continue
        applies = _applies(section, variant, has_earlier_version)
        if applies == "yes":
            findings.append(
                _finding(
                    "missing_section",
                    "error",
                    f"The section “{section['title']}” is missing.",
                    section=section_id,
                )
            )
        elif applies == "unknown":
            presence_unknown = True
            findings.append(
                _finding(
                    "presence_unknown",
                    "info",
                    f"“{section['title']}” belongs only when an earlier version exists; say whether one does.",
                    section=section_id,
                )
            )
    highest = -1
    for start in starts:
        index = order.index(start.section_id)
        if index < highest:
            findings.append(
                _finding(
                    "order",
                    "warning",
                    f"“{sections[start.section_id]['title']}” is out of order.",
                    section=start.section_id,
                    line=start.line,
                )
            )
        highest = max(highest, index)
    for start in starts:
        section = sections[start.section_id]
        words = _count(body[start.section_id])
        if words == 0:
            findings.append(
                _finding(
                    "empty_section",
                    "error",
                    f"The section “{section['title']}” has no content.",
                    section=start.section_id,
                    line=start.line,
                )
            )
        budget = section.get("max_words")
        if budget and words > budget:
            findings.append(
                _finding(
                    "over_budget",
                    "warning",
                    f"“{section['title']}” has {words} words; the budget is {budget}.",
                    section=start.section_id,
                    line=start.line,
                    words=words,
                    max_words=budget,
                )
            )
    lead_budget = (payload.get("lead") or {}).get("max_words")
    lead_words = _count(lead_units)
    if lead_budget and lead_words > lead_budget:
        findings.append(
            _finding(
                "over_budget",
                "warning",
                f"The lead has {lead_words} words; the budget is {lead_budget}.",
                section="lead",
                words=lead_words,
                max_words=lead_budget,
            )
        )
    all_units = sorted([u for _, u in draft.units] + draft.heading_units, key=lambda u: u.line)
    for phrase in (payload.get("voice") or {}).get("banned_phrases") or []:
        hits, first = _phrase_hits(phrase, all_units)
        if hits:
            findings.append(
                _finding(
                    "banned_phrase",
                    "warning",
                    f"“{phrase}” appears {hits} time(s).",
                    phrase=phrase,
                    count=hits,
                    line=first,
                )
            )
    truncated = len(findings) > MAX_FINDINGS
    by_title = any(s.by_title for s in starts) or bool(ambiguous)
    return {
        "content_system": ref,
        "digest": digest,
        "checker_version": CHECKER_VERSION,
        "draft_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "source": "markdown",
        "note": SOURCE_NOTE,
        "status": "partial" if by_title or presence_unknown else "checked",
        "findings": findings[:MAX_FINDINGS],
        "truncated": truncated,
        "checklist": list(payload["checklist"]),
    }
