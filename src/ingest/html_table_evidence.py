from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.entities import html5
from html.parser import HTMLParser

_MAX_HTML_CHARS = 1_000_000
_SPACE = " \t\n\r"
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_LEAF_TAGS = _HEADINGS | {"th", "td"}
_PARENTS = {
    **dict.fromkeys(_HEADINGS | {"table"}, {"", "body"}),
    "html": {""},
    "body": {"", "html"},
    "thead": {"table"},
    "tbody": {"table"},
    "tr": {"table", "thead", "tbody"},
    "th": {"tr"},
    "td": {"tr"},
}
_CHAR_REF = re.compile(r"(?:[0-9]{1,7}|[xX][0-9a-fA-F]{1,6})")


class _RejectedHTML(ValueError):
    pass


@dataclass
class _Element:
    tag: str
    start: int
    line: int
    end: int = 0
    children: list[_Element] = field(default_factory=list)
    text: list[str] = field(default_factory=list)


class _TableHTMLParser(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=False)
        self.source = source
        self.line_offsets = [0, *(match.end() for match in re.finditer("\n", source))]
        self.root = _Element("", 0, 1)
        self.stack = [self.root]
        self.cursor = 0
        self.doctype = False

    def _consume(self, raw: str) -> None:
        line, column = self.getpos()
        if self.line_offsets[line - 1] + column != self.cursor or not self.source.startswith(raw, self.cursor):
            raise _RejectedHTML
        self.cursor += len(raw)

    def _literal(self, text: str) -> None:
        current = self.stack[-1]
        if current.tag in _LEAF_TAGS:
            if any(not char.isprintable() and char not in _SPACE for char in text):
                raise _RejectedHTML
            current.text.append(text)
        elif text.strip(_SPACE):
            raise _RejectedHTML

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        parent = self.stack[-1]
        raw = self.get_starttag_text()
        if attrs or raw is None or raw.lower() != f"<{tag}>" or parent.tag not in _PARENTS.get(tag, ()):
            raise _RejectedHTML
        node = _Element(tag, self.cursor, self.getpos()[0])
        self._consume(raw)
        parent.children.append(node)
        self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        node = self.stack[-1]
        raw = self.source[self.cursor : self.cursor + len(tag) + 3]
        if not node.tag or node.tag != tag or raw.lower() != f"</{tag}>":
            raise _RejectedHTML
        self._consume(raw)
        self.stack.pop()
        node.end = self.cursor

    def handle_data(self, data: str) -> None:
        if "<" in data or "&" in data:
            raise _RejectedHTML
        self._consume(data)
        self._literal(data)

    def handle_entityref(self, name: str) -> None:
        literal = html5.get(f"{name};")
        if self.stack[-1].tag not in _LEAF_TAGS or literal is None or not literal.isprintable():
            raise _RejectedHTML
        self._consume(f"&{name};")
        self._literal(literal)

    def handle_charref(self, name: str) -> None:
        if self.stack[-1].tag not in _LEAF_TAGS or not _CHAR_REF.fullmatch(name):
            raise _RejectedHTML
        code = int(name[1:], 16) if name.startswith(("x", "X")) else int(name)
        if not 32 <= code <= 0x10FFFF or not (literal := chr(code)).isprintable():
            raise _RejectedHTML
        self._consume(f"&#{name};")
        self._literal(literal)

    def handle_decl(self, decl: str) -> None:
        if self.doctype or self.root.children or decl.lower() != "doctype html":
            raise _RejectedHTML
        self._consume(f"<!{decl}>")
        self.doctype = True

    def handle_comment(self, data: str) -> None:
        raise _RejectedHTML

    handle_pi = handle_comment
    unknown_decl = handle_comment


def _contents(root: _Element) -> tuple[_Element, _Element]:
    content = root.children
    if len(content) == 1 and content[0].tag == "html":
        content = content[0].children
        if len(content) != 1 or content[0].tag != "body":
            raise _RejectedHTML
    if len(content) == 1 and content[0].tag == "body":
        content = content[0].children
    if len(content) != 2 or content[0].tag not in _HEADINGS or content[1].tag != "table":
        raise _RejectedHTML
    return content[0], content[1]


def _table_rows(table: _Element) -> list[_Element]:
    tags = [child.tag for child in table.children]
    if tags and all(tag == "tr" for tag in tags):
        return table.children
    if tags not in (["thead"], ["tbody"], ["thead", "tbody"]):
        raise _RejectedHTML
    if tags[0] == "thead" and len(table.children[0].children) != 1:
        raise _RejectedHTML
    return [row for section in table.children for row in section.children]


def read_single_html_table(text: str) -> tuple[str, list[str], list[tuple[int, str, list[str]]]] | None:
    if not text or len(text) > _MAX_HTML_CHARS or "\r" in text.replace("\r\n", ""):
        return None
    parser = _TableHTMLParser(text)
    try:
        parser.feed(text)
        parser.close()
        if len(parser.stack) != 1 or parser.cursor != len(text):
            return None
        heading, table = _contents(parser.root)
        title = "".join(heading.text)
        rows = _table_rows(table)
        if not title.strip(_SPACE) or not rows or any(cell.tag != "th" for cell in rows[0].children):
            return None
        headers = ["".join(cell.text) for cell in rows[0].children]
        if not headers or len(set(headers)) != len(headers) or any(not header.strip(_SPACE) for header in headers):
            return None
        values = []
        for row in rows[1:]:
            quote = text[row.start : row.end]
            if (
                "\n" in quote
                or "\r" in quote
                or len(row.children) != len(headers)
                or any(cell.tag != "td" for cell in row.children)
            ):
                return None
            values.append((row.line, quote, ["".join(cell.text) for cell in row.children]))
        return title, headers, values
    except (AssertionError, ValueError):
        return None
