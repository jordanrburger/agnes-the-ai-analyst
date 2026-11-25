from __future__ import annotations

import re
import string
from bisect import bisect_right
from dataclasses import dataclass, field
from html.entities import html5

from src.artifacts.media_scan import _COMMENT_END, _FOREIGN, _NAME, _RAW_TEXT, NotConvertible, _parse_tag

SEPARATOR = "\x00"
_CHARREF = re.compile(r"&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)")
_SKIPPED = _RAW_TEXT | {"noscript"}
_REFUSED = frozenset({"plaintext"})
_FORM_CONTROLS = frozenset({"select", "option", "optgroup", "datalist", "button"})
_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "keygen", "link", "meta", "param", "source"}
    | {"track", "wbr"}
)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_HEADING_TAG = re.compile(r"<h[1-6][\t\n\f\r />]", re.IGNORECASE)
_CLOSES_P = _HEADINGS | frozenset(
    {"address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div", "dl", "dd", "dt"}
    | {"fieldset", "figcaption", "figure", "footer", "form", "header", "hgroup", "hr", "li", "listing", "main"}
    | {"menu", "nav", "ol", "p", "pre", "search", "section", "summary", "table", "ul", "xmp"}
)
_SCOPE = frozenset({"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template"})
_BUTTON_SCOPE = _SCOPE | {"button"}
_LIST_SCOPE = _SCOPE | {"ol", "ul"}
_TABLE_SCOPE = frozenset({"html", "table", "template"})
_SPECIAL = _SCOPE | frozenset(
    {"address", "article", "aside", "blockquote", "body", "button", "center", "dd", "details", "dialog", "dir"}
    | {"div", "dl"}
    | {"dt", "fieldset", "figcaption", "figure", "footer", "form", "header", "hgroup", "li", "listing", "main"}
    | {"menu", "nav", "ol", "p", "pre", "search", "section", "summary", "tbody", "tfoot", "thead", "tr", "ul"}
    | _HEADINGS
)
_ITEM_STOP = _SPECIAL - {"address", "div", "p"}
_TABLE_SECTIONS = frozenset({"tbody", "thead", "tfoot"})
_LABEL_PART = re.compile(r"[^A-Za-z0-9_-]+")
_LABEL_CHARS = 32
MAX_OPEN_ELEMENTS = 256
PATH_DEPTH = 4
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_C1 = {number: bytes([number]).decode("cp1252", errors="ignore") for number in range(0x80, 0xA0)}


def ascii_lower(value: str) -> str:
    return value.translate(_ASCII_LOWER)


def _closing(name: str) -> re.Pattern[str]:
    return re.compile(rf"</{re.escape(name)}(?=[\t\n\f\r />])", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True)
class Unit:
    decoded_start: int
    decoded_end: int
    source_start: int
    source_end: int


@dataclass
class TextNode:
    index: int
    source_start: int
    source_end: int
    decoded: str
    offset: int
    units: list[Unit] = field(default_factory=list)
    unit_starts: list[int] = field(default_factory=list)
    path: tuple[str, ...] = ()
    heading: int | None = None
    break_before: bool = False

    def source_at(self, index: int) -> int | None:
        if not self.units:
            return self.source_start + index
        slot = bisect_right(self.unit_starts, index) - 1
        if slot < 0:
            return self.source_start + index
        unit = self.units[slot]
        if index == unit.decoded_start:
            return unit.source_start
        if index < unit.decoded_end:
            return None
        return unit.source_end + (index - unit.decoded_end)


@dataclass
class TextScan:
    nodes: list[TextNode]
    joined: str
    headings: list[int] = field(default_factory=list)
    uncounted_headings: bool = False

    def find(self, needle: str, cap: int | None = None) -> list[tuple[TextNode, int]]:
        found: list[tuple[TextNode, int]] = []
        starts = [node.offset for node in self.nodes]
        position = self.joined.find(needle)
        while position >= 0 and (cap is None or len(found) < cap):
            node = self.nodes[bisect_right(starts, position) - 1]
            found.append((node, position - node.offset))
            position = self.joined.find(needle, position + 1)
        return found

    def plain(self) -> str:
        return "".join(node.decoded for node in self.nodes)

    def markup(self, text: str) -> str:
        parts: list[str] = []
        cursor = 0
        for node in self.nodes:
            parts.append(text[cursor : node.source_start])
            cursor = node.source_end
        parts.append(text[cursor:])
        return "".join(parts)


def _numeric(name: str) -> str:
    digits = name[1:].rstrip(";")
    hexadecimal = digits[:1] in "xX"
    significant = (digits[1:] if hexadecimal else digits).lstrip("0") or "0"
    if len(significant) > 8:
        return "\ufffd"
    number = int(significant, 16) if hexadecimal else int(significant)
    if number == 0 or number > 0x10FFFF or 0xD800 <= number <= 0xDFFF:
        return "�"
    return _C1.get(number) or chr(number)


def _reference(name: str) -> tuple[int, str] | None:
    if name.startswith("#"):
        return len(name) + 1, _numeric(name)
    if name in html5:
        return len(name) + 1, html5[name]
    for size in range(len(name) - 1, 1, -1):
        if name[:size] in html5:
            return size + 1, html5[name[:size]]
    return None


def _decode(text: str, start: int, end: int) -> tuple[str, list[Unit]]:
    if "&" not in text[start:end]:
        return text[start:end], []
    parts: list[str] = []
    units: list[Unit] = []
    size = 0
    cursor = start
    for match in _CHARREF.finditer(text, start, end):
        literal = text[cursor : match.start()]
        parts.append(literal)
        size += len(literal)
        resolved = _reference(match.group(1))
        if resolved is None:
            parts.append(match.group(0))
            size += len(match.group(0))
            cursor = match.end()
            continue
        consumed, value = resolved
        units.append(Unit(size, size + len(value), match.start(), match.start() + consumed))
        parts.append(value)
        size += len(value)
        rest = match.group(0)[consumed:]
        parts.append(rest)
        size += len(rest)
        cursor = match.end()
    parts.append(text[cursor:end])
    return "".join(parts), units


def _name(text: str, lt: int, closing: bool) -> str:
    matched = _NAME.match(text, lt + (2 if closing else 1))
    if matched is None:
        raise NotConvertible("a tag without a name")
    return ascii_lower(matched.group(0))


def _doctype_end(text: str, lt: int) -> int:
    close = text.find(">", lt)
    if close < 0:
        raise NotConvertible("a doctype that is never closed")
    declaration = text[lt:close]
    if declaration.count('"') % 2 or declaration.count("'") % 2:
        raise NotConvertible("a doctype with an unclosed quoted identifier")
    return close + 1


def _skip_raw(text: str, name: str, end: int) -> tuple[int, int]:
    closing = _closing(name).search(text, end)
    if closing is None:
        return len(text), len(text)
    if name == "script":
        lowered = ascii_lower(text[end : closing.start()])
        opened = lowered.find("<!--")
        if opened >= 0 and "<script" in lowered[opened:]:
            raise NotConvertible("a script with an escaped script inside")
    _, _, _, after = _parse_tag(text, closing.start())
    return closing.start(), after


def _label(name: str, attributes: list[tuple[str, str | None, int, int]]) -> str:
    values = {key: value or "" for key, value, _, _ in attributes}
    label = _LABEL_PART.sub("", name)[:_LABEL_CHARS] or "element"
    ident = _LABEL_PART.sub("", values.get("id", ""))[:_LABEL_CHARS]
    if ident:
        label += f"#{ident}"
    classes = values.get("class", "").split()
    first = _LABEL_PART.sub("", classes[0])[:_LABEL_CHARS] if classes else ""
    if first:
        label += f".{first}"
    return label


def _find(elements: list[tuple[str, str, int]], names: frozenset[str], stop: frozenset[str]) -> int | None:
    for position in range(len(elements) - 1, -1, -1):
        name = elements[position][0]
        if name in names:
            return position
        if name in stop:
            return None
    return None


def _pop_to(elements: list[tuple[str, str, int]], names: frozenset[str], stop: frozenset[str]) -> None:
    position = _find(elements, names, stop)
    if position is not None:
        del elements[position:]


def _implied_closes(elements: list[tuple[str, str, int]], name: str) -> None:
    if name in _CLOSES_P:
        _pop_to(elements, frozenset({"p"}), _BUTTON_SCOPE)
    if name in _HEADINGS and elements and elements[-1][0] in _HEADINGS:
        elements.pop()
    if name == "li":
        _pop_to(elements, frozenset({"li"}), _ITEM_STOP - {"li"})
    elif name in ("dt", "dd"):
        _pop_to(elements, frozenset({"dt", "dd"}), _ITEM_STOP - {"dt", "dd"})
    elif name in ("td", "th"):
        _pop_to(elements, frozenset({"td", "th"}), _TABLE_SCOPE | {"tr"})
    elif name == "tr":
        _pop_to(elements, frozenset({"tr"}), _TABLE_SCOPE | _TABLE_SECTIONS)
        _pop_to(elements, frozenset({"td", "th"}), _TABLE_SCOPE | _TABLE_SECTIONS)
    elif name in _TABLE_SECTIONS:
        position = _find(elements, frozenset({"table"}), frozenset({"html", "template"}))
        if position is not None:
            del elements[position + 1 :]
    elif name == "option" and elements and elements[-1][0] == "option":
        elements.pop()
    elif name == "optgroup":
        if elements and elements[-1][0] == "option":
            elements.pop()
        if elements and elements[-1][0] == "optgroup":
            elements.pop()


def _open(
    elements: list[tuple[str, str, int]], name: str, attributes: list[tuple[str, str | None, int, int]], at: int
) -> None:
    _implied_closes(elements, name)
    if name in _VOID:
        return
    if len(elements) < MAX_OPEN_ELEMENTS:
        elements.append((name, _label(name, attributes), at))


def _close(elements: list[tuple[str, str, int]], name: str) -> None:
    if name == "template":
        _pop_to(elements, frozenset({"template"}), frozenset())
    elif name == "p":
        _pop_to(elements, frozenset({"p"}), _BUTTON_SCOPE)
    elif name == "li":
        _pop_to(elements, frozenset({"li"}), _LIST_SCOPE)
    elif name in ("dt", "dd", *_HEADINGS):
        _pop_to(elements, frozenset({name}) if name in ("dt", "dd") else _HEADINGS, _SCOPE)
    elif name in ("td", "th", "tr", *_TABLE_SECTIONS, "table"):
        _pop_to(elements, frozenset({name}), _TABLE_SCOPE - {name})
    elif name in _SPECIAL:
        _pop_to(elements, frozenset({name}), _SCOPE - {name})
    else:
        _pop_to(elements, frozenset({name}), _SPECIAL)


_BREAKS = frozenset({"br", "hr", "p", "div", "li", "tr", "td", "th"})


def scan_text(text: str) -> TextScan:
    nodes: list[TextNode] = []
    pieces: list[str] = []
    offset = 0
    cursor = 0
    run = 0
    foreign: list[str] = []
    template = 0
    template_marks: list[int] = []
    controls: list[str] = []
    elements: list[tuple[str, str, int]] = []
    headings: list[int] = []
    uncounted = False
    pending_break = False

    def emit(stop: int) -> None:
        nonlocal offset, pending_break
        if stop <= run or foreign or template or controls:
            return
        decoded, units = _decode(text, run, stop)
        heading = next((start for name, _, start in reversed(elements) if name in _HEADINGS), None)
        nodes.append(
            TextNode(
                len(nodes),
                run,
                stop,
                decoded,
                offset,
                units,
                [unit.decoded_start for unit in units],
                tuple(label for _, label, _ in elements[-PATH_DEPTH:]),
                heading,
                pending_break,
            )
        )
        pending_break = False
        pieces.append(decoded)
        offset += len(decoded) + len(SEPARATOR)

    while True:
        lt = text.find("<", cursor)
        if lt < 0:
            break
        following = text[lt + 1 : lt + 2]
        if text.startswith("<!--", lt):
            emit(lt)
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
            cursor = run = end
            continue
        if following == "!":
            emit(lt)
            if ascii_lower(text[lt : lt + 9]) == "<!doctype":
                cursor = run = _doctype_end(text, lt)
                continue
            if foreign and text.startswith("<![CDATA[", lt):
                close = text.find("]]>", lt)
                if close < 0:
                    raise NotConvertible("a CDATA section that is never closed")
                cursor = run = close + 3
                continue
            raise NotConvertible("a markup declaration")
        if following == "?":
            raise NotConvertible("a processing instruction")
        if following == "/":
            after = text[lt + 2 : lt + 3]
            if after == ">":
                emit(lt)
                cursor = run = lt + 3
                continue
            if not (after.isascii() and after.isalpha()):
                raise NotConvertible("a malformed end tag")
            emit(lt)
            _, _, _, end = _parse_tag(text, lt)
            name = _name(text, lt, True)
            inside_foreign = bool(foreign)
            if foreign:
                if name not in foreign:
                    raise NotConvertible(f"a closing </{name}> that does not match an open element inside svg or math")
                del foreign[len(foreign) - 1 - foreign[::-1].index(name) :]
            elif name == "template" and template:
                template -= 1
                if template_marks:
                    del controls[template_marks.pop() :]
            elif name in _FORM_CONTROLS and name in controls:
                del controls[len(controls) - 1 - controls[::-1].index(name) :]
            if not inside_foreign:
                _close(elements, name)
                if name in _BREAKS:
                    pending_break = True
            cursor = run = end
            continue
        if not (following.isascii() and following.isalpha()):
            cursor = lt + 1
            continue
        emit(lt)
        _, _, attributes, end = _parse_tag(text, lt)
        name = _name(text, lt, False)
        cursor = run = end
        if name in _REFUSED:
            raise NotConvertible(f"<{name}>")
        closed = text[end - 2 : end] == "/>"
        if name in _HEADINGS and (
            foreign or template or controls or any(open_name in _HEADINGS for open_name, _, _ in elements)
        ):
            uncounted = True
        if foreign and closed:
            continue
        if name in _SKIPPED:
            _, cursor = _skip_raw(text, name, end)
            if name == "noscript" and _HEADING_TAG.search(text, end, cursor):
                uncounted = True
            run = cursor
            continue
        if foreign:
            foreign.append(name)
            continue
        if name in _FOREIGN:
            if not closed:
                foreign.append(name)
            continue
        if name == "template":
            template += 1
            template_marks.append(len(controls))
        elif name in _FORM_CONTROLS and not closed:
            controls.append(name)
        _open(elements, name, attributes, lt)
        if name in _HEADINGS and not template and not controls:
            headings.append(lt)
        if name in _BREAKS:
            pending_break = True
    emit(len(text))
    return TextScan(nodes, SEPARATOR.join(pieces), headings, uncounted)
