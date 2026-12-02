from __future__ import annotations

import hashlib
import html
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.media_scan import NotConvertible, splice
from src.artifacts.text_edit_companion import patch_companion
from src.artifacts.text_scan import TextNode, TextScan, scan_text

MAX_CANDIDATES = 5
SEARCH_CAP = 100
CONTEXT_CHARS = 40
CONTEXT_HEADING_CHARS = 120
SPAN_TEXT_CHARS = 300
_HTML_SPACE = " \t\n\f\r"
_SPAN_ID = re.compile(r"s([0-9]+)_([0-9a-f]{12})")
_CURSOR_VERSION = re.compile(r"v[1-9][0-9]{0,9}")
_CURSOR_OFFSET = re.compile(r"[0-9]{1,16}")


@dataclass(frozen=True)
class Replacement:
    new: str
    old: str | None = None
    span: str | None = None


def _invalid(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError("invalid_edit", 422, message, extra=extra or None)


def escape_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@dataclass(frozen=True)
class Planned:
    html: str
    companion: str | None
    companion_state: str
    markup_unchanged: bool
    text_changes: int
    replacements: tuple[tuple[str, str], ...] = ()


def _context(decoded: str, at: int, size: int) -> str:
    before = decoded[max(0, at - CONTEXT_CHARS) : at]
    middle = decoded[at : at + size]
    if len(middle) > 2 * CONTEXT_CHARS:
        middle = middle[:CONTEXT_CHARS] + "\u2026" + middle[-CONTEXT_CHARS:]
    return before + middle + decoded[at + size : at + size + CONTEXT_CHARS]


def _not_found(index: int, old: str, document: str, scan: TextScan) -> ArtifactError:
    decoded = html.unescape(old)
    if decoded != old and scan.find(decoded, 1):
        reason = "source_form"
        message = (
            f"Replacement {index + 1}: the text is written the way the page source spells it, "
            "with character references such as &amp;"
        )
        hint = "send old_text as a reader sees it, decoded: write & instead of &amp; and < instead of &lt;"
    elif old in scan.plain():
        reason = "crosses_markup"
        message = (
            f"Replacement {index + 1}: the text runs across markup (a tag or a comment); "
            "a text edit changes the text of one element at a time"
        )
        hint = "split it into one replacement per element, for example around bold or linked words"
    elif old in document or escape_text(old) in document:
        reason = "not_editable_here"
        message = (
            f"Replacement {index + 1}: the text appears only where a text edit cannot change it: in markup, "
            "an attribute, a script, a style, a comment, the page title, a form field, a template or an SVG"
        )
        hint = "tell the person this text cannot be changed by a text edit"
    else:
        reason = "missing"
        message = f"Replacement {index + 1}: the text was not found on the page"
        hint = "copy the text exactly as the page shows it, including spaces and punctuation"
    return ArtifactError(
        "text_not_found",
        409,
        message,
        hint=hint,
        extra={"replacement": index, "reason": reason},
    )


@dataclass(frozen=True)
class _Match:
    index: int
    node: TextNode
    at: int
    start: int
    end: int


def _resolve(document: str, scan: TextScan, index: int, old: str) -> _Match:
    found = scan.find(old, SEARCH_CAP)
    if not found:
        raise _not_found(index, old, document, scan)
    if len(found) > 1:
        raise ArtifactError(
            "text_ambiguous",
            409,
            f"Replacement {index + 1}: the text occurs {len(found)}{'+' if len(found) == SEARCH_CAP else ''} "
            "times on the page",
            hint="include more of the surrounding text so it matches exactly once",
            extra={
                "replacement": index,
                "occurrences": len(found),
                "candidates": [_context(node.decoded, at, len(old)) for node, at in found[:MAX_CANDIDATES]],
            },
        )
    node, at = found[0]
    start = node.source_at(at)
    end = node.source_at(at + len(old))
    if start is None or end is None:
        raise ArtifactError(
            "text_cuts_entity",
            409,
            f"Replacement {index + 1}: the text starts or ends inside a character reference such as &NotEqualTilde;",
            hint="include the whole character in old_text",
            extra={"replacement": index},
        )
    return _Match(index, node, at, start, end)


def _scan(document: str) -> TextScan:
    try:
        return scan_text(document)
    except NotConvertible as exc:
        raise ArtifactError(
            "document_not_editable",
            422,
            f"the page cannot take a text edit because it contains {exc.construct}",
            hint="tell the person; publishing a rewritten page is a separate decision",
            extra={"construct": exc.construct},
        ) from exc


def _neighbours_changed() -> ArtifactError:
    return ArtifactError(
        "neighbouring_text_changed",
        409,
        "the new text would change how the text or markup next to it is read, for example by extending a "
        "character reference such as &#65; or &not",
        hint="include the neighbouring character reference in old_text, or start new_text differently",
    )


def _verify(document: str, scan: TextScan, edited: str, matches: list[_Match], pairs: list[tuple[str, str]]) -> bool:
    try:
        after = scan_text(edited)
    except NotConvertible as exc:
        raise _neighbours_changed() from exc
    texts = [node.decoded for node in scan.nodes]
    for match in sorted(matches, key=lambda item: (item.node.index, item.at), reverse=True):
        old, new = pairs[match.index]
        content = texts[match.node.index]
        texts[match.node.index] = content[: match.at] + new + content[match.at + len(old) :]
    expected = [content for content in texts if content]
    actual = [node.decoded for node in after.nodes if node.decoded]
    markup_unchanged = scan.markup(document) == after.markup(edited)
    if expected != actual or not markup_unchanged:
        raise _neighbours_changed()
    return markup_unchanged


def _trimmed(node: TextNode) -> tuple[int, int]:
    stripped = node.decoded.strip(_HTML_SPACE)
    if not stripped:
        return 0, 0
    lead = len(node.decoded) - len(node.decoded.lstrip(_HTML_SPACE))
    return lead, lead + len(stripped)


def span_id(document_sha256: str, node: TextNode) -> str:
    material = f"{document_sha256}:{node.index}:{node.source_start}:{node.source_end}"
    return f"s{node.index}_{hashlib.sha256(material.encode('utf-8')).hexdigest()[:12]}"


def _span(document: str, scan: TextScan, index: int, span: str) -> _Match:
    matched = _SPAN_ID.fullmatch(span)
    node = scan.nodes[int(matched.group(1))] if matched and int(matched.group(1)) < len(scan.nodes) else None
    digest = hashlib.sha256(document.encode("utf-8")).hexdigest()
    if node is None or span_id(digest, node) != span:
        raise ArtifactError(
            "span_not_found",
            409,
            f"Replacement {index + 1}: the span is not a text span of the version being edited",
            hint="read the outline of from_version again and use its span ids",
            extra={"replacement": index},
        )
    lead, end = _trimmed(node)
    start = node.source_at(lead)
    stop = node.source_at(end)
    if end == lead or start is None or stop is None:
        raise ArtifactError(
            "span_not_found",
            409,
            f"Replacement {index + 1}: the span has no editable text",
            hint="read the outline of from_version again",
            extra={"replacement": index},
        )
    return _Match(index, node, lead, start, stop)


def outline_cursor(offset: int, version: int | None) -> str:
    from app.cursor import encode_cursor, encode_key_cursor

    return encode_cursor(offset) if version is None else encode_key_cursor([f"v{version}", str(offset)])


def outline_offset(cursor: str | None, version: int | None) -> int:
    from app.cursor import decode_cursor, decode_key_cursor

    unknown = ArtifactError("invalid_cursor", 400, "the cursor is not one this outline issued")
    try:
        if version is None:
            return decode_cursor(cursor)
        key = decode_key_cursor(cursor, parts=2)
    except ValueError as exc:
        raise unknown from exc
    if key is None:
        return 0
    issued, offset = key
    if not (_CURSOR_VERSION.fullmatch(issued) and _CURSOR_OFFSET.fullmatch(offset)):
        raise unknown
    number = int(issued[1:])
    if number != version:
        raise ArtifactError(
            "invalid_cursor",
            400,
            f"the cursor belongs to the outline of v{number}, not v{version}",
            hint=f"repeat with version {number}, or list v{version} again without a cursor",
            extra={"cursor_version": number},
        )
    return int(offset)


def outline(
    document: str, cursor: str | None, limit: int, *, version: int | None = None, sections: list[dict] | None = None
) -> dict[str, Any]:
    from src.artifacts.span_sections import html_sections

    offset = outline_offset(cursor, version)
    scan = _scan(document)
    addresses = html_sections(document, scan, sections)
    digest = hashlib.sha256(document.encode("utf-8")).hexdigest()
    listed: list[tuple[TextNode, str]] = []
    raw_headings: dict[int, str] = {}
    for node in scan.nodes:
        if node.heading is not None:
            joiner = " " if node.break_before and node.heading in raw_headings else ""
            raw_headings[node.heading] = raw_headings.get(node.heading, "") + joiner + node.decoded
        lead, end = _trimmed(node)
        if end != lead:
            listed.append((node, node.decoded[lead:end]))
    total = len(listed)
    counts = Counter(text for _, text in listed)
    seen: Counter[str] = Counter()
    headings: dict[int, str] = {}
    current: str | None = None
    spans: list[dict[str, Any]] = []
    for position, (node, text) in enumerate(listed):
        seen[text] += 1
        heading = current
        if node.heading is not None:
            headings.setdefault(node.heading, " ".join(raw_headings[node.heading].split())[:CONTEXT_HEADING_CHARS])
            current = headings[node.heading]
            heading = next((value for key, value in reversed(headings.items()) if key != node.heading), None)
        if not offset <= position < offset + limit:
            continue
        span: dict[str, Any] = {
            "id": span_id(digest, node),
            "index": position,
            "text": text[:SPAN_TEXT_CHARS],
            "chars": len(text),
            "truncated": len(text) > SPAN_TEXT_CHARS,
            "path": " > ".join(node.path),
            "heading": heading[:CONTEXT_HEADING_CHARS] if heading else None,
            "duplicates": counts[text],
            "occurrence": seen[text],
            "section_id": addresses.get(node.index),
        }
        if counts[text] > 1:
            span["before"] = listed[position - 1][1][-CONTEXT_CHARS:] if position > 0 else None
            span["after"] = listed[position + 1][1][:CONTEXT_CHARS] if position + 1 < total else None
        spans.append(span)
    after = offset + len(spans)
    more = after < total
    return {
        "html_sha256": digest,
        "total_spans": total,
        "data": spans,
        "has_more": more,
        "next_cursor": outline_cursor(after, version) if more else None,
    }


def plan(
    document: str, companion: str | None, replacements: list[Replacement], *, allow_unchanged: bool = False
) -> Planned:
    scan = _scan(document)
    matches: list[_Match] = []
    pairs: list[tuple[str, str]] = []
    for index, item in enumerate(replacements):
        if item.span is not None:
            match = _span(document, scan, index, item.span)
            old = match.node.decoded[match.at : _trimmed(match.node)[1]]
        else:
            old = item.old or ""
            match = _resolve(document, scan, index, old)
        matches.append(match)
        pairs.append((old, item.new))
    ordered = sorted(matches, key=lambda match: (match.start, match.end))
    for previous, current in zip(ordered, ordered[1:]):
        if current.start < previous.end:
            raise ArtifactError(
                "overlapping_edits",
                422,
                "Two replacements change overlapping text",
                hint="merge the overlapping replacements into one",
                extra={"replacements": sorted([previous.index, current.index])},
            )
    edited = splice(document, [(match.start, match.end, escape_text(pairs[match.index][1])) for match in matches])
    if edited == document:
        if allow_unchanged:
            return Planned(document, companion, "none", True, 0)
        raise _invalid("The replacements change nothing")
    markup_unchanged = _verify(document, scan, edited, matches, pairs)
    if companion is None:
        return Planned(edited, None, "none", markup_unchanged, len(pairs), tuple(pairs))
    return Planned(edited, patch_companion(companion, pairs), "patched", markup_unchanged, len(pairs), tuple(pairs))
