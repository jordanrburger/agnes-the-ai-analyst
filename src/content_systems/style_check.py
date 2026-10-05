from __future__ import annotations

import bisect
import hashlib
import re
from dataclasses import dataclass
from typing import Any

from src.artifacts.builder import make_markdown
from src.content_systems.check import CHECKER_VERSION, MAX_FINDINGS, SOURCE_NOTE

SEGMENTER_VERSION = 1
ADVISORY_LANGUAGE = "en"
ABBREVIATIONS: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "e.g.",
            "i.e.",
            "p.m.",
            "a.m.",
            "etc.",
            "vs.",
            "dr.",
            "mr.",
            "mrs.",
            "ms.",
            "prof.",
            "fig.",
            "no.",
            "approx.",
            "inc.",
            "ltd.",
            "cf.",
            "st.",
            "jr.",
            "sr.",
            "al.",
            "est.",
            "min.",
            "max.",
        }
    ),
    "cs": frozenset(
        {
            "atd.",
            "apod.",
            "např.",
            "tj.",
            "tzn.",
            "tzv.",
            "mj.",
            "resp.",
            "popř.",
            "př.",
            "č.",
            "str.",
            "tel.",
            "ing.",
            "mgr.",
            "doc.",
            "prof.",
            "s.r.o.",
            "a.s.",
            "kč.",
            "hod.",
            "min.",
            "max.",
            "příp.",
            "cca.",
            "viz.",
            "pozn.",
            "obr.",
            "tab.",
        }
    ),
}
_ALL_ABBREVIATIONS = frozenset().union(*ABBREVIATIONS.values())
_TERMINATORS = ".!?…"
_OPENERS = "\"“„‘‚'(["
_CLOSERS = "\"”“’‘')]"
_CODE_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_BE_RE = r"(?:am|is|are|was|were|be|been|being)"
_IRREGULAR_PARTICIPLES = (
    "known|given|done|made|taken|shown|seen|written|sent|built|kept|held|found|run|set|put|left|lost|paid|"
    "told|chosen|broken|begun|driven|eaten|fallen|gone|grown|hidden|stolen|thrown|worn|read"
)
_PASSIVE_RE = re.compile(rf"\b{_BE_RE}\s+(?:\w+ly\s+)?(?:\w{{2,}}ed|{_IRREGULAR_PARTICIPLES})\b", re.IGNORECASE)
_PROGRESSIVE_RE = re.compile(rf"\b{_BE_RE}\s+(?:\w+ly\s+)?\w{{3,}}ing\b", re.IGNORECASE)
_ADVISORY_PATTERNS = {"passive_voice": _PASSIVE_RE, "progressive": _PROGRESSIVE_RE}
_ADVISORY_MESSAGES = {
    "passive_voice": "Advisory: this sentence may use the passive voice.",
    "progressive": "Advisory: this sentence may use a progressive tense.",
}


@dataclass
class _Block:
    kind: str
    line: int
    text: str
    newlines: list[int]


def _inline_text(token: Any) -> str:
    parts: list[str] = []
    in_autolink = False
    spans = _CODE_SPAN_RE.finditer(token.content or "")
    for child in token.children or []:
        kind = child.type
        if kind == "link_open":
            in_autolink = child.markup in ("linkify", "autolink")
        elif kind == "link_close":
            in_autolink = False
        elif in_autolink:
            continue
        elif kind == "code_inline":
            span = next(spans, None)
            parts.append("\n" * span.group(0).count("\n") if span else "")
        elif kind == "text":
            parts.append(child.content)
        elif kind in ("softbreak", "hardbreak"):
            parts.append("\n")
    return _URL_RE.sub("", "".join(parts))


def _blocks(markdown: str) -> list[_Block]:
    tokens = make_markdown().parse(markdown)
    blocks: list[_Block] = []
    excluded = 0
    list_items = 0
    for i, token in enumerate(tokens):
        kind = token.type
        if kind in ("blockquote_open", "table_open"):
            excluded += 1
        elif kind in ("blockquote_close", "table_close"):
            excluded -= 1
        elif kind == "list_item_open":
            list_items += 1
        elif kind == "list_item_close":
            list_items -= 1
        elif kind == "inline" and excluded == 0 and i > 0 and tokens[i - 1].type == "paragraph_open":
            text = _inline_text(token)
            if text.strip():
                line = tokens[i - 1].map[0] + 1 if tokens[i - 1].map else 1
                newlines = [m.start() for m in re.finditer("\n", text)]
                blocks.append(_Block("list_item" if list_items else "paragraph", line, text, newlines))
    return blocks


def _is_abbreviation(
    text: str, end: int, start: int, abbreviations: frozenset[str], next_is_upper: bool = False
) -> bool:
    begin = end
    while begin > start and not text[begin - 1].isspace():
        begin -= 1
    token = text[begin:end].lower().lstrip(_OPENERS)
    if token in abbreviations:
        return True
    if len(token) == 2:
        return token[0].isalpha() and token[1] == "."
    return _is_dotted_letters(token) and not next_is_upper


def _is_dotted_letters(token: str) -> bool:
    if len(token) < 4 or len(token) % 2:
        return False
    return all(ch.isalpha() if index % 2 == 0 else ch == "." for index, ch in enumerate(token))


def _is_ellipsis(run: str) -> bool:
    return "…" in run or (len(run) >= 3 and set(run) == {"."})


def _segment(text: str, abbreviations: frozenset[str]) -> list[tuple[int, str]]:
    sentences: list[tuple[int, str]] = []
    size = len(text)
    start = 0
    i = 0
    while i < size:
        if text[i] not in _TERMINATORS:
            i += 1
            continue
        run_start = i
        run_end = i
        while run_end < size and text[run_end] in _TERMINATORS:
            run_end += 1
        close_end = run_end
        while close_end < size and text[close_end] in _CLOSERS:
            close_end += 1
        if close_end >= size or not text[close_end].isspace():
            i = close_end
            continue
        boundary = close_end
        while boundary < size and text[boundary].isspace():
            boundary += 1
        i = boundary
        if boundary >= size:
            continue
        run = text[run_start:run_end]
        if _is_ellipsis(run):
            probe = boundary
            while probe < size and text[probe] in _OPENERS:
                probe += 1
            if probe < size and text[probe].islower():
                continue
        next_is_upper = text[boundary].isupper()
        if run == "." and _is_abbreviation(text, run_end, start, abbreviations, next_is_upper):
            continue
        sentences.append((start, text[start:boundary].strip()))
        start = boundary
    tail = text[start:].strip()
    if tail:
        sentences.append((start, tail))
    return sentences


def _word_count(text: str) -> int:
    return sum(1 for token in text.split() if any(ch.isalnum() for ch in token))


def _line_at(block: _Block, offset: int) -> int:
    text = block.text
    while offset < len(text) and text[offset].isspace():
        offset += 1
    return block.line + bisect.bisect_left(block.newlines, offset)


def _finding(code: str, severity: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, "message": message, **{k: v for k, v in extra.items() if v is not None}}


class _Findings:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.truncated = False
        self.cutoff: tuple | None = None

    @staticmethod
    def _key(finding: dict[str, Any]) -> tuple:
        return (finding.get("line") or 0, finding["code"], finding.get("phrase") or "", finding["message"])

    def wants(self, line: int) -> bool:
        if self.cutoff is None or line <= self.cutoff[0]:
            return True
        self.truncated = True
        return False

    def add(self, finding: dict[str, Any]) -> None:
        if self.cutoff is not None and self._key(finding) > self.cutoff:
            self.truncated = True
            return
        self.items.append(finding)
        if len(self.items) > 2 * MAX_FINDINGS:
            self.trim()

    def trim(self) -> None:
        self.items.sort(key=self._key)
        if len(self.items) > MAX_FINDINGS:
            self.truncated = True
            self.cutoff = self._key(self.items[MAX_FINDINGS - 1])
            del self.items[MAX_FINDINGS:]

    def result(self) -> list[dict[str, Any]]:
        self.trim()
        return self.items


def _avoid_patterns(payload: dict) -> list[tuple[re.Pattern[str], dict]]:
    patterns = []
    seen: set[tuple[str, str | None]] = set()
    for entry in payload.get("avoid") or []:
        identity = (" ".join(entry["text"].split()).casefold(), entry.get("use"))
        if identity in seen:
            continue
        seen.add(identity)
        escaped = r"\s+".join(re.escape(part) for part in entry["text"].split())
        patterns.append((re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE), entry))
    return patterns


def check_style(
    payload: dict,
    markdown: str,
    *,
    ref: str,
    digest: str,
    language: str | None,
) -> dict[str, Any]:
    effective = language.strip().lower() if language and language.strip() else "unknown"
    abbreviations = ABBREVIATIONS.get(effective, _ALL_ABBREVIATIONS)
    sentence = payload.get("sentence") or {}
    sentence_limits = {
        "list_item": sentence.get("max_words_in_lists"),
        "paragraph": sentence.get("max_words_in_paragraphs"),
    }
    max_sentences = (payload.get("paragraph") or {}).get("max_sentences")
    advisory = list(payload.get("advisory") or [])
    skipped: list[str] = []
    findings = _Findings()
    if effective not in ABBREVIATIONS:
        skipped.append("abbreviations")
    advisory_active = effective == ADVISORY_LANGUAGE
    if advisory and not advisory_active:
        for name in advisory:
            skipped.append(name)
            findings.add(
                _finding(
                    "not_checked",
                    "info",
                    f"The advisory check {name} runs on English text only; the document language is {effective}.",
                )
            )
    avoid = _avoid_patterns(payload)
    for block in _blocks(markdown):
        sentences = _segment(block.text, abbreviations)
        limit = sentence_limits[block.kind]
        for offset, text in sentences:
            line = _line_at(block, offset)
            words = _word_count(text)
            if limit and words > limit and findings.wants(line):
                findings.add(
                    _finding(
                        "sentence_too_long",
                        "warning",
                        f"This sentence has {words} words; the limit for a {block.kind.replace('_', ' ')} is {limit}.",
                        line=line,
                        kind=block.kind,
                        observed=words,
                        limit=limit,
                    )
                )
            if advisory_active:
                for name in advisory:
                    if findings.wants(line) and _ADVISORY_PATTERNS[name].search(text):
                        findings.add(_finding(name, "warning", _ADVISORY_MESSAGES[name], line=line, kind=block.kind))
        counted = sum(1 for _, text in sentences if _word_count(text))
        if block.kind == "paragraph" and max_sentences and counted > max_sentences:
            findings.add(
                _finding(
                    "paragraph_too_long",
                    "warning",
                    f"This paragraph has {counted} sentences; the limit is {max_sentences}.",
                    line=block.line,
                    kind="paragraph",
                    observed=counted,
                    limit=max_sentences,
                )
            )
        for pattern, entry in avoid:
            for hit in pattern.finditer(block.text):
                hit_line = _line_at(block, hit.start())
                if not findings.wants(hit_line):
                    break
                use = entry.get("use")
                findings.add(
                    _finding(
                        "avoid_word",
                        "warning",
                        f"“{hit.group(0)}” is on the avoid list" + (f"; use “{use}”." if use else "."),
                        line=hit_line,
                        kind=block.kind,
                        phrase=entry["text"],
                        suggestion=use,
                    )
                )
    collected = findings.result()
    return {
        "content_system": ref,
        "digest": digest,
        "checker_version": CHECKER_VERSION,
        "draft_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "source": "markdown",
        "note": SOURCE_NOTE + ("" if collected else " Configured checks passed."),
        "status": "partial" if skipped else "checked",
        "findings": collected,
        "truncated": findings.truncated,
        "checklist": list(payload["checklist"]),
        "segmenter_version": SEGMENTER_VERSION,
        "effective_language": effective,
        "skipped_checks": skipped,
    }
