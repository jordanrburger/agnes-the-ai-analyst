from __future__ import annotations

import html
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from html.entities import html5

from src.artifacts.media_scan import _COMMENT_END, _FOREIGN, _RAW_TEXT, NotConvertible, _parse_tag

SEPARATOR = "\x00"
_CHARREF = re.compile(r"&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)")
_SKIPPED = _RAW_TEXT | {"noscript"}
_REFUSED = frozenset({"plaintext"})


@dataclass(frozen=True)
class Unit:
    decoded_start: int
    decoded_end: int
    source_start: int
    source_end: int


@dataclass
class TextNode:
    source_start: int
    source_end: int
    decoded: str
    offset: int
    units: list[Unit] = field(default_factory=list)
    unit_starts: list[int] = field(default_factory=list)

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

    def find(self, needle: str, cap: int) -> list[tuple[TextNode, int]]:
        found: list[tuple[TextNode, int]] = []
        starts = [node.offset for node in self.nodes]
        position = self.joined.find(needle)
        while position >= 0 and len(found) < cap:
            node = self.nodes[bisect_right(starts, position) - 1]
            found.append((node, position - node.offset))
            position = self.joined.find(needle, position + 1)
        return found

    def plain(self) -> str:
        return "".join(node.decoded for node in self.nodes)


def _reference(name: str) -> tuple[int, str] | None:
    if name.startswith("#"):
        return len(name) + 1, html.unescape("&" + name)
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


def scan_text(text: str) -> TextScan:
    nodes: list[TextNode] = []
    pieces: list[str] = []
    offset = 0
    length = len(text)
    cursor = 0
    run = 0
    foreign = 0
    template = 0

    def emit(stop: int) -> None:
        nonlocal offset
        if stop <= run or foreign or template:
            return
        decoded, units = _decode(text, run, stop)
        nodes.append(TextNode(run, stop, decoded, offset, units, [unit.decoded_start for unit in units]))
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
            if text[lt : lt + 9].lower() == "<!doctype":
                close = text.find(">", lt)
                if close < 0:
                    raise NotConvertible("a doctype that is never closed")
                cursor = run = close + 1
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
            name, _, _, end = _parse_tag(text, lt)
            if name in _FOREIGN and foreign:
                foreign -= 1
            elif name == "template" and template and not foreign:
                template -= 1
            cursor = run = end
            continue
        if not (following.isascii() and following.isalpha()):
            cursor = lt + 1
            continue
        emit(lt)
        name, _, _, end = _parse_tag(text, lt)
        cursor = run = end
        if name in _REFUSED:
            raise NotConvertible(f"<{name}>")
        if foreign:
            if name in _FOREIGN and text[end - 2 : end] != "/>":
                foreign += 1
            continue
        if name in _FOREIGN:
            if text[end - 2 : end] != "/>":
                foreign += 1
            continue
        if name == "template":
            template += 1
            continue
        if name in _SKIPPED:
            closing = re.compile(rf"</{re.escape(name)}(?=[\s/>])", re.IGNORECASE).search(text, end)
            stop = length if closing is None else closing.start()
            if name == "script":
                lowered = text[end:stop].lower()
                opened = lowered.find("<!--")
                if opened >= 0 and "<script" in lowered[opened:]:
                    raise NotConvertible("a script with an escaped script inside")
            cursor = run = stop
    emit(length)
    return TextScan(nodes, SEPARATOR.join(pieces))
