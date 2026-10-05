from __future__ import annotations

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
_TERMINATOR_RE = re.compile(r"[.!?]+[\"”’')\]]*(\s+)")
_OPENERS = "\"“‘'(["
_CLOSERS = "\"”’')]"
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


def _inline_text(token: Any) -> str:
    parts: list[str] = []
    in_autolink = False
    for child in token.children or []:
        kind = child.type
        if kind == "link_open":
            in_autolink = child.markup in ("linkify", "autolink")
        elif kind == "link_close":
            in_autolink = False
        elif in_autolink:
            continue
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
                blocks.append(_Block("list_item" if list_items else "paragraph", line, text))
    return blocks


def _is_abbreviation(chunk: str, abbreviations: frozenset[str]) -> bool:
    token = chunk.rsplit(None, 1)[-1].lower() if chunk.strip() else ""
    token = token.lstrip(_OPENERS)
    if token in abbreviations:
        return True
    return len(token) == 2 and token[0].isalpha() and token[1] == "."


def _segment(text: str, abbreviations: frozenset[str]) -> list[tuple[int, str]]:
    sentences: list[tuple[int, str]] = []
    start = 0
    for match in _TERMINATOR_RE.finditer(text):
        end = match.end()
        rest = text[end:].lstrip(_OPENERS)
        if not rest or not (rest[0].isupper() or rest[0].isdigit()):
            continue
        terminator = match.group(0).strip().rstrip(_CLOSERS)
        if terminator == "." and _is_abbreviation(text[start : match.start() + 1], abbreviations):
            continue
        sentences.append((start, text[start:end].strip()))
        start = end
    tail = text[start:].strip()
    if tail:
        sentences.append((start, tail))
    return sentences


def _word_count(text: str) -> int:
    return sum(1 for token in text.split() if any(ch.isalnum() for ch in token))


def _line_at(block: _Block, offset: int) -> int:
    leading = len(block.text[offset:]) - len(block.text[offset:].lstrip())
    return block.line + block.text.count("\n", 0, offset + leading)


def _finding(code: str, severity: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, "message": message, **{k: v for k, v in extra.items() if v is not None}}


def _avoid_patterns(payload: dict) -> list[tuple[re.Pattern[str], dict]]:
    patterns = []
    for entry in payload.get("avoid") or []:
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
    findings: list[dict[str, Any]] = []
    if effective not in ABBREVIATIONS:
        skipped.append("abbreviations")
    advisory_active = effective == ADVISORY_LANGUAGE
    if advisory and not advisory_active:
        for name in advisory:
            skipped.append(name)
            findings.append(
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
            if limit and words > limit:
                findings.append(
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
                    if _ADVISORY_PATTERNS[name].search(text):
                        findings.append(_finding(name, "warning", _ADVISORY_MESSAGES[name], line=line, kind=block.kind))
        counted = sum(1 for _, text in sentences if _word_count(text))
        if block.kind == "paragraph" and max_sentences and counted > max_sentences:
            findings.append(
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
                use = entry.get("use")
                findings.append(
                    _finding(
                        "avoid_word",
                        "warning",
                        f"“{hit.group(0)}” is on the avoid list" + (f"; use “{use}”." if use else "."),
                        line=_line_at(block, hit.start()),
                        kind=block.kind,
                        phrase=entry["text"],
                        suggestion=use,
                    )
                )
    findings.sort(key=lambda f: (f.get("line") or 0, f["code"]))
    truncated = len(findings) > MAX_FINDINGS
    return {
        "content_system": ref,
        "digest": digest,
        "checker_version": CHECKER_VERSION,
        "draft_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "source": "markdown",
        "note": SOURCE_NOTE + ("" if findings else " Configured checks passed."),
        "status": "partial" if skipped else "checked",
        "findings": findings[:MAX_FINDINGS],
        "truncated": truncated,
        "checklist": list(payload["checklist"]),
        "segmenter_version": SEGMENTER_VERSION,
        "effective_language": effective,
        "skipped_checks": skipped,
    }
