from __future__ import annotations

import functools
import html
import re
import unicodedata
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from src.artifacts.errors import ProposalRejected

_URL = re.compile(r"(?:https?://|mailto:|(?<![\w.])www\.)[^\s<>()\[\]\"']+", re.IGNORECASE)
_EXPLICIT_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://|mailto:|www\.)", re.IGNORECASE)
_UNSAFE_DESTINATION = re.compile(
    r"\]\(\s*<?\s*(?:javascript|vbscript|data|file):|^\s*\[[^\]]*\]:\s*<?\s*(?:javascript|vbscript|data|file):",
    re.IGNORECASE | re.MULTILINE,
)
_TASK_CHECKBOX = re.compile(
    r'^<input class="task-list-item-checkbox"(?: checked="checked")?(?: disabled="")? {1,2}type="checkbox">$'
)
_FOOTNOTE_DEFINITION = re.compile(r"^[ \t]{0,3}\[\^[^\]\s]+\]:", re.MULTILINE)
_REFERENCE = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
_KEPT_REFERENCES = frozenset({"&amp;", "&lt;", "&gt;"})
_BIDI = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_DANGEROUS_SCHEMES = frozenset({"javascript", "vbscript", "data", "file"})
_LINK_SCHEMES = frozenset({"http", "https", "mailto"})
_IMAGE_SCHEMES = frozenset({"http", "https"})


@functools.lru_cache(maxsize=1)
def _normalizer() -> Any:
    from src.artifacts.builder import make_markdown

    return make_markdown()


def normalize_url(value: str) -> str:
    parts = urlsplit(_normalizer().normalizeLink(value.strip()))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, parts.fragment))


def written_urls(text: str) -> set[str]:
    found: set[str] = set()
    for match in _URL.finditer(text):
        raw = match.group(0)
        if raw.lower().startswith("www."):
            raw = "http://" + raw
        found.add(normalize_url(raw))
        delimited = match.start() > 0 and text[match.start() - 1] in "<("
        if not delimited:
            found.add(normalize_url(raw.rstrip(".,;:!?")))
    return found


def walk(tokens: list[Any]) -> Any:
    for token in tokens:
        yield token
        if token.children:
            yield from walk(token.children)


def _parse(markdown: str) -> list[Any]:
    return _parse_with_references(markdown)[0]


def _parse_with_references(markdown: str) -> tuple[list[Any], list[str]]:
    from app.switches import switch_value
    from src.artifacts.builder import make_markdown

    env: dict[str, Any] = {}
    tokens = make_markdown(math=bool(switch_value("artifact_web_editor"))).parse(markdown, env)
    return tokens, [str(entry.get("href") or "") for entry in (env.get("references") or {}).values()]


def existing_destinations(markdown: str) -> set[str]:
    found: set[str] = set()
    tokens, definitions = _parse_with_references(markdown)
    found.update(normalize_url(href) for href in definitions)
    for token in walk(tokens):
        if token.type == "link_open" and token.markup != "linkify":
            found.add(normalize_url(str(token.attrGet("href") or "")))
        elif token.type == "image":
            found.add(normalize_url(str(token.attrGet("src") or "")))
    return found


def is_inline_selection(markdown: str) -> bool:
    tokens = _parse(markdown)
    return [token.type for token in tokens] == ["paragraph_open", "inline", "paragraph_close"]


def decode_references(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        return raw if raw in _KEPT_REFERENCES else html.unescape(raw)

    decoded = _REFERENCE.sub(replace, text)
    if any(raw not in _KEPT_REFERENCES for raw in _REFERENCE.findall(decoded)):
        raise ProposalRejected("the text contained a character code the editor cannot keep")
    return decoded


def _check_characters(text: str) -> None:
    for char in text:
        if char in "\n\t\r":
            continue
        if char in _BIDI or 0xE0000 <= ord(char) <= 0xE007F or unicodedata.category(char) in ("Cc", "Cs"):
            raise ProposalRejected("the text contained a control or direction-changing character")


def _check_destination(destination: str, kind: str, permitted: set[str]) -> None:
    scheme = urlsplit(destination.strip()).scheme.lower()
    if scheme in _DANGEROUS_SCHEMES:
        raise ProposalRejected("the text contained a link that is not a web or mail address")
    if kind == "image" and scheme == "mailto":
        raise ProposalRejected("the text contained an image that is not a web address")
    if normalize_url(destination) in permitted:
        return
    allowed = _IMAGE_SCHEMES if kind == "image" else _LINK_SCHEMES
    if scheme not in allowed:
        raise ProposalRejected("the text contained a link or image that is not a web address")
    raise ProposalRejected("the text contained a link or image the person did not give")


def check_text(
    markdown: str,
    *,
    known: set[str],
    person: str = "",
    slides: bool = False,
    original_rules: int = 0,
) -> str:
    text = decode_references(markdown)
    _check_characters(text)
    if _UNSAFE_DESTINATION.search(text):
        raise ProposalRejected("the text contained a link that is not a web or mail address")
    if _FOOTNOTE_DEFINITION.search(text):
        raise ProposalRejected("the text contained a footnote, which the editor cannot keep")
    permitted = known | written_urls(person)
    rules = 0
    tokens, definitions = _parse_with_references(text)
    if definitions:
        raise ProposalRejected("the text contained a reference-style link, which the editor cannot keep")
    for token in walk(tokens):
        for index, child in enumerate(token.children or []):
            if child.type == "link_open" and child.markup == "linkify":
                label = token.children[index + 1].content if index + 1 < len(token.children) else ""
                if _EXPLICIT_ADDRESS.match(label):
                    href = str(child.attrGet("href") or "")
                    if urlsplit(href.strip()).scheme.lower() not in _LINK_SCHEMES:
                        raise ProposalRejected("the text contained a link that is not a web or mail address")
                    _check_destination(href, "link_open", permitted)
        if token.type == "html_inline" and _TASK_CHECKBOX.match(str(token.content).strip()):
            continue
        if token.type in ("html_block", "html_inline"):
            raise ProposalRejected("the text contained HTML, which the assistant may not add")
        if token.type == "front_matter":
            raise ProposalRejected("the text contained front matter, which the assistant may not add")
        if token.type == "fence" and str(token.info).lower().split()[:1] == ["mermaid"]:
            raise ProposalRejected("the text contained a diagram block, which the assistant may not add")
        if token.type == "hr" and token.level == 0:
            rules += 1
        if token.type == "link_open" and token.markup == "linkify":
            continue
        if token.type == "link_open" and token.markup == "autolink":
            raise ProposalRejected("the text contained an address in angle brackets, which the editor cannot keep")
        if token.type in ("link_open", "image"):
            _check_destination(
                str(token.attrGet("href" if token.type == "link_open" else "src") or ""), token.type, permitted
            )
    if slides and rules > original_rules:
        raise ProposalRejected("the text contained a horizontal rule, which would start a new slide")
    return text


def top_level_rules(markdown: str) -> int:
    return sum(1 for token in _parse(markdown) if token.type == "hr" and token.level == 0)
