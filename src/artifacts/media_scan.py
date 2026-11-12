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


class NotConvertible(Exception):
    def __init__(self, construct: str) -> None:
        super().__init__(construct)
        self.construct = construct


class TooManyMedia(Exception):
    pass


_WS = " \t\n\f\r"
_NAME = re.compile(r"[A-Za-z][^\s/>]*")
_ATTR_NAME = re.compile(r"""[^\s"'<>/=]+""")
_UNQUOTED = re.compile(r"""[^\s"'<>`]+""")
_COMMENT_END = re.compile(r"--!?>")
_FOREIGN = frozenset({"svg", "math"})
_REFUSED = frozenset({"plaintext", "noscript"})
_BREAKOUT = frozenset(
    [
        "b",
        "big",
        "blockquote",
        "body",
        "br",
        "center",
        "code",
        "dd",
        "div",
        "dl",
        "dt",
        "em",
        "embed",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "hr",
        "i",
        "img",
        "li",
        "listing",
        "menu",
        "meta",
        "nobr",
        "ol",
        "p",
        "pre",
        "ruby",
        "s",
        "small",
        "span",
        "strong",
        "strike",
        "sub",
        "sup",
        "table",
        "tt",
        "u",
        "ul",
        "var",
    ]
)
_INTEGRATION = frozenset({"title", "desc", "foreignobject", "annotation-xml", "mi", "mo", "mn", "ms", "mtext"})
_INLINE_TAG = re.compile(r"<(/?)([a-z][a-z0-9-]*)", re.IGNORECASE)
_MEDIA_OPEN = re.compile(r"<(?:img|video|audio|source)(?=[\s/>])", re.IGNORECASE)

Attribute = tuple[str, str | None, int, int]


def _parse_tag(text: str, lt: int) -> tuple[str, bool, list[Attribute], int]:
    closing = text.startswith("</", lt)
    named = _NAME.match(text, lt + (2 if closing else 1))
    if named is None:
        raise NotConvertible("a tag without a name")
    name = named.group(0).lower()
    if any(char in name for char in "\"'<=`"):
        raise NotConvertible("a tag name with quotes or markup characters")
    length = len(text)
    position = named.end()
    attributes: list[Attribute] = []
    separated = True
    while True:
        if position >= length:
            raise NotConvertible("a tag that is never closed")
        char = text[position]
        if char == ">":
            return name, closing, attributes, position + 1
        if char in _WS or char == "/":
            position += 1
            separated = True
            continue
        if not separated:
            raise NotConvertible("attributes without a space between them")
        matched = _ATTR_NAME.match(text, position)
        if matched is None:
            raise NotConvertible("a malformed attribute")
        key = matched.group(0).lower()
        position = matched.end()
        probe = position
        while probe < length and text[probe] in _WS:
            probe += 1
        value = None
        start = end = -1
        if probe < length and text[probe] == "=":
            probe += 1
            while probe < length and text[probe] in _WS:
                probe += 1
            if probe >= length:
                raise NotConvertible("a tag that is never closed")
            if text[probe] in "\"'":
                end = text.find(text[probe], probe + 1)
                if end < 0:
                    raise NotConvertible("an attribute value that is never closed")
                start = probe + 1
                position = end + 1
            else:
                unquoted = _UNQUOTED.match(text, probe)
                if unquoted is None:
                    raise NotConvertible("a malformed attribute value")
                start, end = unquoted.start(), unquoted.end()
                position = end
            value = text[start:end]
        attributes.append((key, value, start, end))
        separated = False


def _guard(result: Scan, limit: int | None) -> None:
    if limit is not None and len(result.spans) > limit:
        raise TooManyMedia


def _collect(name: str, attributes: list[Attribute], result: Scan, limit: int | None) -> None:
    counts = Counter(key for key, _, _, _ in attributes)
    for key, value, start, end in attributes:
        if value is None or not _is_data(value):
            continue
        if (name, key) in MEDIA_POSITIONS:
            if counts[key] > 1:
                result.skipped["duplicate_attribute"] += 1
            else:
                result.spans.append(Span(start, end, value, f"{name}/{key}"))
                _guard(result, limit)
        elif name == "a" and key == "href":
            result.skipped["link_target"] += 1


def _count_excluded(result: Scan, reason: str, region: str) -> None:
    if "data:" in region.lower():
        result.skipped[reason] += 1


def scan_html(text: str, limit: int | None = None) -> Scan:
    result = Scan()
    if "data:" not in text.lower():
        return result
    length = len(text)
    cursor = 0
    foreign = 0
    while True:
        lt = text.find("<", cursor)
        if lt < 0:
            break
        following = text[lt + 1 : lt + 2]
        if text.startswith("<!--", lt):
            body = lt + 4
            if text.startswith(">", body):
                end = body + 1
            elif text.startswith("->", body):
                end = body + 2
            else:
                closer = _COMMENT_END.search(text, body)
                if closer is None:
                    raise NotConvertible("a comment that is never closed")
                end = closer.end()
            _count_excluded(result, "comment", text[lt:end])
            cursor = end
            continue
        if following == "!":
            if text[lt : lt + 9].lower() == "<!doctype":
                close = text.find(">", lt)
                if close < 0:
                    raise NotConvertible("a doctype that is never closed")
                cursor = close + 1
                continue
            if foreign and text.startswith("<![CDATA[", lt):
                close = text.find("]]>", lt)
                if close < 0:
                    raise NotConvertible("a CDATA section that is never closed")
                _count_excluded(result, "raw_text", text[lt:close])
                cursor = close + 3
                continue
            raise NotConvertible("a markup declaration")
        if following == "?":
            raise NotConvertible("a processing instruction")
        if following == "/":
            after = text[lt + 2 : lt + 3]
            if after == ">":
                cursor = lt + 3
                continue
            if not (after.isascii() and after.isalpha()):
                raise NotConvertible("a malformed end tag")
            name, _, _, end = _parse_tag(text, lt)
            if name in _FOREIGN and foreign:
                foreign -= 1
            cursor = end
            continue
        if not (following.isascii() and following.isalpha()):
            cursor = lt + 1
            continue
        name, _, attributes, end = _parse_tag(text, lt)
        cursor = end
        if name in _REFUSED:
            raise NotConvertible(f"<{name}>")
        if foreign:
            if name in _BREAKOUT or name in _INTEGRATION or name in MEDIA_TAGS:
                raise NotConvertible(f"<{name}> inside svg or math")
            if name in _FOREIGN and text[end - 2 : end] != "/>":
                foreign += 1
            continue
        if name in _FOREIGN:
            if text[end - 2 : end] != "/>":
                foreign += 1
            continue
        _collect(name, attributes, result, limit)
        if name in _RAW_TEXT:
            closing = re.compile(rf"</{re.escape(name)}(?=[\s/>])", re.IGNORECASE).search(text, end)
            stop = length if closing is None else closing.start()
            region = text[end:stop]
            if name == "script":
                lowered = region.lower()
                opened = lowered.find("<!--")
                if opened >= 0 and "<script" in lowered[opened:]:
                    raise NotConvertible("a script with an escaped script inside")
            _count_excluded(result, "raw_text", region)
            cursor = stop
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
_WORK_BUDGET = 20_000_000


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


def _inline_state(tokens: list, result: Scan) -> tuple[Counter, Counter, Counter, Counter]:
    rendered: Counter = Counter()
    excluded: Counter = Counter()
    tags: Counter = Counter()
    excluded_tags: Counter = Counter()
    for token in tokens:
        if token.type != "inline":
            continue
        open_name: str | None = None
        for child in token.children or ():
            if child.type == "html_inline":
                if open_name and not _MEDIA_OPEN.match(child.content):
                    _count_excluded(result, "raw_text", child.content)
                found = _INLINE_TAG.match(child.content)
                if found is None:
                    continue
                name = found.group(2).lower()
                if not found.group(1) and (name in _REFUSED or name in _FOREIGN):
                    raise NotConvertible(f"<{name}>")
                if not found.group(1) and name in _RAW_TEXT and open_name is None:
                    open_name = name
                elif found.group(1) and name == open_name:
                    open_name = None
                if _MEDIA_OPEN.match(child.content):
                    (excluded_tags if open_name else tags)[child.content] += 1
            elif child.type == "text":
                if open_name:
                    _count_excluded(result, "raw_text", child.content)
            elif child.type == "link_open":
                target = child.attrGet("href")
                if isinstance(target, str) and _is_data(target):
                    result.skipped["link_target"] += 1
            elif child.type == "image":
                source = child.attrGet("src")
                if isinstance(source, str) and _is_data(source):
                    (excluded if open_name else rendered)[source] += 1
        if open_name is not None:
            raise NotConvertible(f"<{open_name}> that is never closed")
    return rendered, excluded, tags, excluded_tags


def scan_markdown(text: str, limit: int | None = None) -> Scan:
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
        if token.type in {"fence", "code_block", "front_matter", "mermaid", "html_block"}:
            begin, finish = offset(token.map[0]), offset(token.map[1])
            masked.append((begin, finish))
            if token.type == "html_block":
                inner = scan_html(text[begin:finish], limit)
                result.skipped.update(inner.skipped)
                for span in inner.spans:
                    result.spans.append(Span(span.start + begin, span.end + begin, span.value, span.position))
                _guard(result, limit)
            else:
                _count_excluded(result, "code", text[begin:finish])
    masked.sort()
    mask_starts = [begin for begin, _ in masked]
    code = _code_spans(text, masked, mask_starts)
    for begin, finish in code:
        _count_excluded(result, "code", text[begin:finish])
    masked.extend(code)
    masked.sort()
    mask_starts = [begin for begin, _ in masked]

    def inside(index: int) -> bool:
        return _in_ranges(masked, mask_starts, index)

    rendered, excluded, rendered_tags, excluded_tags = _inline_state(tokens, result)

    candidates: list[Span] = []
    budget = _WORK_BUDGET
    cursor = 0
    next_close = -2
    while True:
        found = text.find("![", cursor)
        if found < 0:
            break
        cursor = found + 2
        if inside(found):
            continue
        if next_close < cursor:
            next_close = text.find("]", cursor)
            if next_close < 0:
                break
        gap = next_close - cursor
        if gap > _ALT_LIMIT:
            continue
        budget -= gap + 1
        if budget < 0:
            raise NotConvertible("too many unclosed image starts")
        segment = text[cursor:next_close]
        close = next_close if "[" not in segment and "\\" not in segment else _close_bracket(text, cursor)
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
        if limit is not None and len(candidates) + len(result.spans) > limit:
            raise TooManyMedia

    seen = Counter(span.value for span in candidates)
    for span in candidates:
        wanted = rendered.get(span.value, 0)
        if seen[span.value] == wanted:
            result.spans.append(span)
        elif excluded.get(span.value, 0):
            result.skipped["raw_text"] += 1
        elif wanted == 0:
            result.skipped["not_rendered_as_image"] += 1
        else:
            result.skipped["ambiguous"] += 1

    raw: list[tuple[int, str, list[Attribute], int]] = []
    for match in _MEDIA_OPEN.finditer(text):
        if inside(match.start()):
            continue
        try:
            name, closing, attributes, end = _parse_tag(text, match.start())
        except NotConvertible:
            result.skipped["malformed_markup"] += 1
            continue
        if not closing:
            raw.append((match.start(), name, attributes, end))
            if limit is not None and len(raw) + len(result.spans) > limit:
                raise TooManyMedia
    seen_tags = Counter(text[begin:end] for begin, _, _, end in raw)
    for begin, name, attributes, end in raw:
        key = text[begin:end]
        if not rendered_tags.get(key, 0) and excluded_tags.get(key, 0) and seen_tags[key] == excluded_tags[key]:
            if any(value is not None and _is_data(value) for _, value, _, _ in attributes):
                result.skipped["raw_text"] += 1
        elif seen_tags[key] == rendered_tags.get(key, 0):
            _collect(name, attributes, result, limit)
        elif any(value is not None and _is_data(value) for _, value, _, _ in attributes):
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
