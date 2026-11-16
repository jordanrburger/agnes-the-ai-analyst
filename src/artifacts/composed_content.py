from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from src.artifacts.errors import ArtifactError

COMPONENT_TAGS = frozenset({"agnes-chart", "agnes-table", "agnes-kpi"})
BLOCK_TAGS = frozenset(
    {
        "section",
        "article",
        "header",
        "footer",
        "aside",
        "nav",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "ul",
        "ol",
        "dl",
        "table",
        "figure",
        "blockquote",
        "pre",
        "hr",
        "details",
    }
    | COMPONENT_TAGS
)
INNER_TAGS = frozenset(
    {
        "li",
        "dt",
        "dd",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "caption",
        "colgroup",
        "col",
        "figcaption",
        "summary",
        "a",
        "img",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "s",
        "small",
        "sub",
        "sup",
        "mark",
        "span",
        "br",
        "abbr",
        "cite",
        "q",
        "time",
        "kbd",
        "code",
        "var",
        "samp",
        "del",
        "ins",
        "wbr",
    }
)
VOID_TAGS = frozenset({"br", "hr", "img", "col", "wbr"})
TEXT_ONLY_REFUSED = frozenset({"hr"}) | COMPONENT_TAGS
GLOBAL_ATTRS = frozenset({"id", "class", "title", "lang", "dir", "role", "hidden", "tabindex"})
COMPONENT_ATTRS = frozenset(
    {
        "data",
        "query",
        "type",
        "x",
        "y",
        "series",
        "columns",
        "labels",
        "key",
        "label",
        "value",
        "format",
        "unit",
        "target",
        "target-query",
        "target-value",
        "direction",
        "at-risk",
        "off-track",
    }
)
TAG_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "target", "rel", "hreflang"}),
    "img": frozenset({"src", "alt", "width", "height", "loading", "decoding"}),
    "td": frozenset({"colspan", "rowspan", "headers"}),
    "th": frozenset({"colspan", "rowspan", "headers", "scope", "abbr"}),
    "ol": frozenset({"start", "reversed", "type"}),
    "li": frozenset({"value"}),
    "time": frozenset({"datetime"}),
    "blockquote": frozenset({"cite"}),
    "q": frozenset({"cite"}),
    "del": frozenset({"cite", "datetime"}),
    "ins": frozenset({"cite", "datetime"}),
    "col": frozenset({"span"}),
    "colgroup": frozenset({"span"}),
    "details": frozenset({"open"}),
    **{tag: COMPONENT_ATTRS for tag in COMPONENT_TAGS},
}
URL_ATTRS = frozenset({"href", "src", "cite"})
_REFUSED_HINTS = {
    "script": "put scripts in the behaviour part",
    "style": "put CSS in the design part",
    "link": "put CSS in the design part",
    "iframe": "embedded frames are not allowed in content",
    "object": "embedded objects are not allowed in content",
    "embed": "embedded objects are not allowed in content",
}
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
AUTO_ID_RE = re.compile(r"b([1-9][0-9]{0,8})")
DATASET_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):")
_IMAGE_DATA_RE = re.compile(r"data:image/(png|jpeg|gif|webp);base64,[a-z0-9+/=\s]*")
_CONTROL_RE = re.compile(r"[\x00-\x20\x7f]+")
_WS_RE = re.compile(r"\s+")
MAX_PREVIEW_CHARS = 120
MAX_DEPTH = 200


def grammar_error(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError(
        "content_grammar",
        422,
        message,
        hint="content holds tagged text only: CSS goes to the design part, scripts to the behaviour part",
        extra=extra or None,
    )


@dataclass
class Text:
    value: str


@dataclass
class Element:
    tag: str
    attrs: list[tuple[str, str | None]] = field(default_factory=list)
    children: list[Element | Text] = field(default_factory=list)

    def get(self, name: str) -> str | None:
        for key, value in self.attrs:
            if key == name:
                return value
        return None

    def set(self, name: str, value: str) -> None:
        for index, (key, _) in enumerate(self.attrs):
            if key == name:
                self.attrs[index] = (name, value)
                return
        self.attrs.insert(0, (name, value))


Node = Element | Text


def _safe_url(tag: str, name: str, value: str) -> bool:
    cleaned = _CONTROL_RE.sub("", value).lower()
    if tag == "img" and name == "src" and cleaned.startswith("data:"):
        return bool(_IMAGE_DATA_RE.fullmatch(value.strip().lower()))
    match = _SCHEME_RE.match(cleaned)
    if match is None:
        return True
    allowed = {"http", "https"} | ({"mailto", "tel"} if name == "href" else set())
    return match.group(1) in allowed


def _check_attrs(tag: str, attrs: list[tuple[str, str | None]], line: int) -> list[tuple[str, str | None]]:
    seen: set[str] = set()
    allowed = TAG_ATTRS.get(tag, frozenset())
    for name, value in attrs:
        if name in seen:
            raise grammar_error(f"<{tag}> on line {line} repeats the attribute {name}", line=line)
        seen.add(name)
        if name == "style":
            raise grammar_error(
                f"<{tag}> on line {line} has an inline style; put CSS in the design part and use a class",
                line=line,
            )
        if name.startswith("on"):
            raise grammar_error(
                f"<{tag}> on line {line} has the event handler {name}; put scripts in the behaviour part", line=line
            )
        known = (
            name in GLOBAL_ATTRS
            or name in allowed
            or (name.startswith("aria-") and len(name) > 5)
            or (name.startswith("data-") and len(name) > 5)
        )
        if not known:
            raise grammar_error(
                f"<{tag}> on line {line} has the attribute {name}, which content does not allow", line=line
            )
        if name in URL_ATTRS and value is not None and not _safe_url(tag, name, value):
            raise grammar_error(f"<{tag}> on line {line} has a {name} with a scheme content does not allow", line=line)
        if name == "id" and (value is None or not ID_RE.fullmatch(value)):
            raise grammar_error(
                f"<{tag}> on line {line} has an id that is not a letter followed by up to 63 letters, digits, - or _",
                line=line,
            )
        if name == "data" and tag in COMPONENT_TAGS and (value is None or not DATASET_NAME_RE.fullmatch(value)):
            raise grammar_error(f"<{tag}> on line {line} names a dataset that is not a valid dataset name", line=line)
    return list(attrs)


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#root")
        self.stack: list[Element] = [self.root]

    def _line(self) -> int:
        return self.getpos()[0]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, closing=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, closing=True)

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], *, closing: bool) -> None:
        line = self._line()
        if tag in _REFUSED_HINTS:
            raise grammar_error(f"<{tag}> on line {line} is not allowed in content; {_REFUSED_HINTS[tag]}", line=line)
        if tag in {"html", "head", "body", "meta", "title", "base"}:
            raise grammar_error(
                f"<{tag}> on line {line}: send only the page body's content; Agnes supplies the page shell", line=line
            )
        if tag not in BLOCK_TAGS and tag not in INNER_TAGS:
            raise grammar_error(f"<{tag}> on line {line} is not an element content allows", line=line)
        element = Element(tag, _check_attrs(tag, attrs, line))
        self.stack[-1].children.append(element)
        if tag in VOID_TAGS:
            return
        if closing:
            raise grammar_error(f"<{tag}/> on line {line} must be written with a closing tag", line=line)
        if len(self.stack) > MAX_DEPTH:
            raise grammar_error(f"<{tag}> on line {line} is nested deeper than {MAX_DEPTH} elements", line=line)
        self.stack.append(element)

    def handle_endtag(self, tag: str) -> None:
        line = self._line()
        if tag in VOID_TAGS:
            return
        if len(self.stack) == 1 or self.stack[-1].tag != tag:
            open_tag = self.stack[-1].tag if len(self.stack) > 1 else None
            expected = f"</{open_tag}>" if open_tag else "no closing tag"
            raise grammar_error(
                f"</{tag}> on line {line} does not match the open element; expected {expected}", line=line
            )
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        children = self.stack[-1].children
        if children and isinstance(children[-1], Text):
            children[-1].value += data
        else:
            children.append(Text(data))

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        raise grammar_error("a document type declaration is not allowed in content; Agnes supplies the page shell")

    def handle_pi(self, data: str) -> None:
        raise grammar_error("processing instructions are not allowed in content")

    def unknown_decl(self, data: str) -> None:
        raise grammar_error("CDATA and other declarations are not allowed in content")


def parse(fragment: str) -> Element:
    if not isinstance(fragment, str):
        raise grammar_error("content must be text")
    if "\x00" in fragment:
        raise grammar_error("content contains a NUL character")
    builder = _Builder()
    try:
        builder.feed(fragment)
        builder.close()
    except ArtifactError:
        raise
    except Exception as exc:
        raise grammar_error(f"content could not be read as HTML: {exc}") from exc
    if len(builder.stack) > 1:
        raise grammar_error(f"<{builder.stack[-1].tag}> is never closed")
    return builder.root


def _attr(name: str, value: str | None) -> str:
    if value is None:
        return f" {name}"
    return f' {name}="{html.escape(value, quote=True)}"'


def _write(node: Node, out: list[str], *, keep_text: bool = True) -> None:
    if isinstance(node, Text):
        if keep_text:
            out.append(html.escape(node.value, quote=False))
        return
    out.append(f"<{node.tag}{''.join(_attr(k, v) for k, v in node.attrs)}>")
    if node.tag in VOID_TAGS:
        return
    for child in node.children:
        _write(child, out, keep_text=keep_text)
    out.append(f"</{node.tag}>")


def serialize(root: Element) -> str:
    out: list[str] = []
    for child in root.children:
        _write(child, out)
    return "".join(out)


def structure_sha256(root: Element) -> str:
    out: list[str] = []
    for child in root.children:
        _write(child, out, keep_text=False)
    return hashlib.sha256("".join(out).encode("utf-8")).hexdigest()


def walk(node: Element):
    pending = [child for child in reversed(node.children) if isinstance(child, Element)]
    while pending:
        element = pending.pop()
        yield element
        pending.extend(child for child in reversed(element.children) if isinstance(child, Element))


def check_depth(root: Element) -> None:
    pending = [(child, 1) for child in root.children if isinstance(child, Element)]
    while pending:
        element, depth = pending.pop()
        if depth > MAX_DEPTH:
            raise grammar_error(f"the content is nested deeper than {MAX_DEPTH} elements")
        pending.extend((child, depth + 1) for child in element.children if isinstance(child, Element))


def text_of(node: Node) -> str:
    if isinstance(node, Text):
        return node.value
    return "".join(text_of(child) for child in node.children)


def _ids(root: Element) -> dict[str, Element]:
    found: dict[str, Element] = {}
    for element in walk(root):
        value = element.get("id")
        if value is None:
            continue
        if value in found:
            raise grammar_error(f"the id {value} is used twice; block ids must be unique")
        found[value] = element
    return found


def assign_ids(root: Element, taken: set[str] | None = None) -> None:
    known = set(_ids(root)) | set(taken or ())
    counter = max((int(m.group(1)) for m in map(AUTO_ID_RE.fullmatch, known) if m), default=0)
    for element in walk(root):
        if element.tag in BLOCK_TAGS and element.get("id") is None:
            counter += 1
            while f"b{counter}" in known:
                counter += 1
            element.set("id", f"b{counter}")
            known.add(f"b{counter}")


def normalize(fragment: str) -> str:
    root = parse(fragment)
    assign_ids(root)
    return serialize(root)


_SEPARATED = BLOCK_TAGS | frozenset({"li", "dt", "dd", "tr", "th", "td", "caption", "figcaption", "summary", "br"})


def _spaced(node: Node) -> str:
    if isinstance(node, Text):
        return node.value
    inner = "".join(_spaced(child) for child in node.children)
    return f" {inner} " if node.tag in _SEPARATED else inner


def preview(element: Element) -> tuple[str, int]:
    text = _WS_RE.sub(" ", "".join(_spaced(child) for child in element.children)).strip()
    return text[:MAX_PREVIEW_CHARS], len(text)


def blocks(root: Element) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def visit(node: Element, parent: str | None, depth: int) -> None:
        for child in node.children:
            if not isinstance(child, Element):
                continue
            if child.tag in BLOCK_TAGS:
                block_id = child.get("id") or ""
                text, chars = preview(child)
                entry: dict[str, Any] = {
                    "id": block_id,
                    "tag": child.tag,
                    "parent": parent,
                    "depth": depth,
                    "text": text,
                    "chars": chars,
                    "truncated": chars > len(text),
                }
                if child.tag in COMPONENT_TAGS and child.get("data"):
                    entry["dataset"] = child.get("data")
                out.append(entry)
                visit(child, block_id, depth + 1)
            else:
                visit(child, parent, depth)

    visit(root, None, 0)
    return out


def classes(root: Element) -> set[str]:
    found: set[str] = set()
    for element in walk(root):
        value = element.get("class")
        if value:
            found.update(value.split())
    return found


def components(root: Element) -> list[Element]:
    return [element for element in walk(root) if element.tag in COMPONENT_TAGS]


def datasets_used(root: Element) -> set[str]:
    return {str(element.get("data")) for element in components(root) if element.get("data")}


def _locate(root: Element, block_id: str) -> tuple[Element, int, Element]:
    def search(node: Element) -> tuple[Element, int, Element] | None:
        for index, child in enumerate(node.children):
            if not isinstance(child, Element):
                continue
            if child.get("id") == block_id:
                return node, index, child
            found = search(child)
            if found is not None:
                return found
        return None

    found = search(root)
    if found is None or found[2].tag not in BLOCK_TAGS:
        raise ArtifactError(
            "block_not_found",
            422,
            f"No block with id {block_id} in this version's content",
            hint="read the block ids with artifact_outline of from_version",
            extra={"block_id": block_id},
        )
    return found


def _fragment_blocks(fragment: str, *, single: bool) -> list[Node]:
    parsed = parse(fragment)
    nodes = parsed.children
    elements = [node for node in nodes if isinstance(node, Element)]
    stray = [node for node in nodes if isinstance(node, Text) and node.value.strip()]
    if stray or not elements:
        raise grammar_error("the html must be one or more block elements, with no loose text around them")
    for element in elements:
        if element.tag not in BLOCK_TAGS:
            raise grammar_error(f"<{element.tag}> is not a block; send a block element such as <p> or <section>")
    if single and len(elements) != 1:
        raise grammar_error("set_block takes exactly one element")
    return nodes


def set_text(root: Element, block_id: str, text: str) -> None:
    _, _, element = _locate(root, block_id)
    if element.tag in TEXT_ONLY_REFUSED:
        raise grammar_error(f"block {block_id} is a <{element.tag}>, which holds no text; use set_block")
    if any(child.tag in BLOCK_TAGS for child in walk(element)):
        raise grammar_error(
            f"block {block_id} holds other blocks; set the text of one of them, or use set_block",
            block_id=block_id,
        )
    element.children = [Text(text)]


def set_block(root: Element, block_id: str, fragment: str) -> None:
    parent, index, _ = _locate(root, block_id)
    nodes = [node for node in _fragment_blocks(fragment, single=True) if isinstance(node, Element)]
    replacement = nodes[0]
    if replacement.get("id") is None:
        replacement.set("id", block_id)
    parent.children[index] = replacement


def insert_block(root: Element, fragment: str, *, after: str | None, before: str | None) -> None:
    nodes = _fragment_blocks(fragment, single=False)
    if after is not None and before is not None:
        raise grammar_error("insert_block takes after or before, not both")
    if after is None and before is None:
        root.children.extend([Text("\n"), *nodes])
        return
    parent, index, _ = _locate(root, str(after if after is not None else before))
    at = index + 1 if after is not None else index
    parent.children[at:at] = nodes


def delete_block(root: Element, block_id: str) -> None:
    parent, index, _ = _locate(root, block_id)
    del parent.children[index]


def check_ids(root: Element) -> None:
    _ids(root)
