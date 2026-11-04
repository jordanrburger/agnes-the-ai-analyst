from __future__ import annotations

import base64
import binascii
import hashlib
import html
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import unquote

MEDIA_POSITIONS = frozenset(
    {
        ("img", "src"),
        ("video", "src"),
        ("video", "poster"),
        ("audio", "src"),
        ("source", "src"),
    }
)
MEDIA_TAGS = frozenset(tag for tag, _ in MEDIA_POSITIONS)
_RAW_TEXT = frozenset({"script", "style", "textarea", "title", "xmp", "iframe", "noembed", "noframes"})
_TAG_OPEN = re.compile(r"<([A-Za-z][^\s/>]*)")
_ATTRIBUTE = re.compile(r"""([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>][^\s>]*)))?""")
_DATA = re.compile(r"data:", re.IGNORECASE)
_DATA_HEADER = re.compile(r"data:([^,]*),", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_REFERENCE = re.compile(r"^ {0,3}\[[^\]\n]+\]:[ \t]*\n?[ \t]*<?data:", re.IGNORECASE | re.MULTILINE)
_MARKDOWN_IMAGE_DEST = re.compile(
    r"""\(\s*(?:<([^<>\n]*)>|([^\s()<>]+))(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"""
)
_ALT_LIMIT = 4096
_CHUNK = 1 << 20


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    value: str
    position: str


@dataclass
class Scan:
    spans: list[Span] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)


def _is_data(value: str) -> bool:
    return _DATA.match(value.lstrip()) is not None


def scan_html(text: str) -> Scan:
    result = Scan()
    if "data:" not in text.lower():
        return result
    length = len(text)
    cursor = 0
    while True:
        lt = text.find("<", cursor)
        if lt < 0:
            break
        if text.startswith("<!--", lt):
            close = text.find("-->", lt + 4)
            cursor = length if close < 0 else close + 3
            continue
        if text.startswith(("<!", "<?", "</"), lt):
            close = text.find(">", lt)
            cursor = length if close < 0 else close + 1
            continue
        opened = _TAG_OPEN.match(text, lt)
        if opened is None:
            cursor = lt + 1
            continue
        name = opened.group(1).lower()
        attributes: list[tuple[str, str | None, int, int]] = []
        position = opened.end()
        closed = False
        malformed = False
        while position < length:
            while position < length and (text[position].isspace() or text[position] == "/"):
                position += 1
            if position >= length:
                break
            if text[position] == ">":
                closed = True
                position += 1
                break
            matched = _ATTRIBUTE.match(text, position)
            if matched is None or matched.end() == position:
                malformed = True
                break
            if matched.group(2) is not None:
                attributes.append((matched.group(1).lower(), matched.group(2), matched.start(2), matched.end(2)))
            elif matched.group(3) is not None:
                attributes.append((matched.group(1).lower(), matched.group(3), matched.start(3), matched.end(3)))
            elif matched.group(4) is not None:
                attributes.append((matched.group(1).lower(), matched.group(4), matched.start(4), matched.end(4)))
            else:
                attributes.append((matched.group(1).lower(), None, -1, -1))
            position = matched.end()
        if malformed or not closed:
            if name in MEDIA_TAGS or name == "a":
                result.skipped["malformed_markup"] += 1
            break
        counts = Counter(key for key, _, _, _ in attributes)
        for key, value, start, end in attributes:
            if value is None or not _is_data(value):
                continue
            if (name, key) in MEDIA_POSITIONS:
                if counts[key] > 1:
                    result.skipped["duplicate_attribute"] += 1
                else:
                    result.spans.append(Span(start, end, value, f"{name}/{key}"))
            elif name == "a" and key == "href":
                result.skipped["link_target"] += 1
        cursor = position
        if name in _RAW_TEXT:
            closing = re.compile(rf"</{re.escape(name)}(?=[\s/>])", re.IGNORECASE).search(text, cursor)
            cursor = length if closing is None else closing.start()
    return result


def _line_starts(text: str) -> list[int]:
    starts = [0]
    starts.extend(match.end() for match in _LINE_BREAK.finditer(text))
    return starts


def _close_bracket(text: str, start: int) -> int:
    depth = 1
    stop = min(len(text), start + _ALT_LIMIT)
    index = start
    while index < stop:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


_BACKTICKS = re.compile(r"`+")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")


def _in_ranges(ranges: list[tuple[int, int]], starts: list[int], index: int) -> bool:
    slot = bisect_right(starts, index) - 1
    return slot >= 0 and ranges[slot][0] <= index < ranges[slot][1]


def _code_spans(text: str, blocks: list[tuple[int, int]], starts: list[int]) -> list[tuple[int, int]]:
    runs = [(m.start(), m.end()) for m in _BACKTICKS.finditer(text) if not _in_ranges(blocks, starts, m.start())]
    by_size: dict[int, list[int]] = {}
    for position, (begin, after) in enumerate(runs):
        by_size.setdefault(after - begin, []).append(position)
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(runs):
        begin, after = runs[index]
        slashes = 0
        while begin - slashes - 1 >= 0 and text[begin - slashes - 1] == "\\":
            slashes += 1
        if slashes % 2:
            index += 1
            continue
        size = after - begin
        same = by_size[size]
        slot = bisect_right(same, index)
        close = same[slot] if slot < len(same) else None
        if close is None or _BLANK_LINE.search(text, after, runs[close][0]):
            index += 1
            continue
        spans.append((begin, runs[close][1]))
        index = close + 1
    return spans


def scan_markdown(text: str) -> Scan:
    result = Scan()
    if "data:" not in text.lower():
        return result
    from src.artifacts.builder import make_markdown

    tokens = make_markdown(math=True).parse(text)
    starts = _line_starts(text)

    def offset(line: int) -> int:
        return starts[line] if line < len(starts) else len(text)

    masked: list[tuple[int, int]] = []
    for token in tokens:
        if token.map is None:
            continue
        if token.type in {"fence", "code_block", "front_matter", "mermaid"} or token.type == "html_block":
            masked.append((offset(token.map[0]), offset(token.map[1])))
        if token.type == "html_block":
            begin, finish = offset(token.map[0]), offset(token.map[1])
            inner = scan_html(text[begin:finish])
            result.skipped.update(inner.skipped)
            for span in inner.spans:
                result.spans.append(Span(span.start + begin, span.end + begin, span.value, span.position))
    masked.sort()
    mask_starts = [begin for begin, _ in masked]
    masked.extend(_code_spans(text, masked, mask_starts))
    masked.sort()
    mask_starts = [begin for begin, _ in masked]

    def inside(index: int) -> bool:
        slot = bisect_right(mask_starts, index) - 1
        return slot >= 0 and masked[slot][0] <= index < masked[slot][1]

    rendered: Counter = Counter()
    for token in tokens:
        for child in token.children or ():
            if child.type == "image":
                source = child.attrGet("src")
                if isinstance(source, str) and _is_data(source):
                    rendered[source] += 1

    candidates: list[Span] = []
    cursor = 0
    while True:
        found = text.find("![", cursor)
        if found < 0:
            break
        cursor = found + 2
        if inside(found):
            continue
        close = _close_bracket(text, found + 2)
        if close < 0 or close + 1 >= len(text) or text[close + 1] != "(":
            continue
        matched = _MARKDOWN_IMAGE_DEST.match(text, close + 1)
        if matched is None:
            continue
        group = 1 if matched.group(1) is not None else 2
        value = matched.group(group)
        if not _is_data(value):
            continue
        candidates.append(Span(matched.start(group), matched.end(group), value, "markdown/image"))

    seen = Counter(span.value for span in candidates)
    for span in candidates:
        wanted = rendered.get(span.value, 0)
        if seen[span.value] == wanted:
            result.spans.append(span)
        elif wanted == 0:
            result.skipped["not_rendered_as_image"] += 1
        else:
            result.skipped["ambiguous"] += 1
    for match in _REFERENCE.finditer(text):
        if not inside(match.start()):
            result.skipped["reference_definition"] += 1
    result.spans.sort(key=lambda span: span.start)
    return result


@dataclass(frozen=True)
class Payload:
    sha256: str
    size: int
    media_type: str
    media_class: str


@dataclass(frozen=True)
class Refused:
    reason: str


def _payload_text(value: str) -> str | None:
    text = html.unescape(value) if "&" in value else value
    text = text.strip()
    header = _DATA_HEADER.match(text)
    if header is None:
        return None
    parameters = [part.strip().lower() for part in header.group(1).split(";")[1:]]
    if "base64" not in parameters:
        return None
    body = text[header.end() :]
    if "%" in body:
        body = unquote(body)
    if body.isascii() and any(char.isspace() for char in body):
        body = _WHITESPACE.sub("", body)
    return body + "=" * (-len(body) % 4)


def decoded_size(body: str) -> int:
    padding = len(body) - len(body.rstrip("="))
    return len(body) * 3 // 4 - padding


def iter_decoded(value: str) -> Iterator[bytes]:
    body = _payload_text(value)
    if body is None:
        raise ValueError("not a valid base64 data URI")
    for begin in range(0, len(body), _CHUNK):
        piece = body[begin : begin + _CHUNK]
        try:
            yield base64.b64decode(piece, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("not a valid base64 data URI") from exc


COMPATIBLE = {
    "img/src": frozenset({"image"}),
    "video/poster": frozenset({"image"}),
    "video/src": frozenset({"video"}),
    "audio/src": frozenset({"audio"}),
    "source/src": frozenset({"image", "video", "audio"}),
    "markdown/image": frozenset({"image"}),
}


def inspect(span: Span, max_bytes: int) -> Payload | Refused:
    from src.artifacts.assets import classify

    body = _payload_text(span.value)
    if body is None:
        return Refused("not_base64")
    if not body.isascii():
        return Refused("invalid_base64")
    if decoded_size(body) > max_bytes:
        return Refused("too_large")
    digest = hashlib.sha256()
    size = 0
    head = b""
    try:
        for chunk in iter_decoded(span.value):
            if len(head) < 64:
                head = (head + chunk)[:64]
            digest.update(chunk)
            size += len(chunk)
    except ValueError:
        return Refused("invalid_base64")
    if size == 0:
        return Refused("empty")
    media_type, media_class = classify(head)
    if media_class == "file":
        return Refused("unsupported_type")
    if media_class not in COMPATIBLE.get(span.position, frozenset()):
        return Refused("type_mismatch")
    return Payload(digest.hexdigest(), size, media_type, media_class)


def splice(text: str, replacements: list[tuple[int, int, str]]) -> str:
    out: list[str] = []
    position = 0
    for start, end, new in sorted(replacements):
        out.append(text[position:start])
        out.append(new)
        position = end
    out.append(text[position:])
    return "".join(out)
