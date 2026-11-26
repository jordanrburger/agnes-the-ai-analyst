from __future__ import annotations

import re

from src.artifacts.links import SNIPPET_START, SNIPPET_STOP

MAX_INPUT_CHARS = 600

_RULE_CHARS = frozenset("-: \t|")
_STAR_RULE_CHARS = frozenset("*_ \t")
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+")
_QUOTE = re.compile(r"^[ \t]*>+[ \t]?")
_BULLET = re.compile(r"^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?")
_LINK = re.compile(r"!?\[([^\[\]]*)\]\([^()]*\)")
_REFERENCE = re.compile(r"\[([^\[\]]+)\]\[[^\[\]]*\]")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_TAG_NAMES = (
    "a|abbr|b|blockquote|br|code|details|div|em|h[1-6]|hr|i|img|kbd|li|ol|p|pre|s|small|span|strong|"
    "sub|summary|sup|table|tbody|td|tfoot|th|thead|tr|u|ul"
)
_ATTRIBUTE = r"[ \t]+[A-Za-z_:][\w:.-]*=(?:\"[^\"<>]*\"|'[^'<>]*'|[^\s\"'<>=`]+)"
_HTML_TAG = re.compile(rf"</?(?:{_TAG_NAMES})(?:{_ATTRIBUTE})*[ \t]*/?>", re.IGNORECASE)
_STAR = re.compile(r"(?<![\w*])\*+(?=[^\s*])|(?<=[^\s*])\*+(?![\w*])")


def _without_comments(text: str) -> str:
    out: list[str] = []
    at = 0
    while True:
        start = text.find("<!--", at)
        if start < 0:
            break
        end = text.find("-->", start + 4)
        if end < 0:
            out.append(text[at:start])
            return "".join(out)
        out.append(text[at:start])
        out.append(" ")
        at = end + 3
    out.append(text[at:])
    return "".join(out)


def _word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _underscore_emphasis(text: str) -> str:
    out: list[str] = []
    at = 0
    scan = 0
    while True:
        start = text.find("__", scan)
        if start < 0:
            break
        end = text.find("__", start + 2)
        if end < 0:
            break
        inner = text[start + 2 : end]
        opens = start == 0 or not _word(text[start - 1])
        closes = end + 2 >= len(text) or not _word(text[end + 2])
        if opens and closes and inner[:1].strip() and "_" not in inner and (" " in inner or "\t" in inner):
            out.append(text[at:start])
            out.append(inner)
            at = scan = end + 2
        else:
            scan = start + 2
    out.append(text[at:])
    return "".join(out)


def _emphasis(text: str) -> str:
    text = text.replace("**", "").replace("~~", "")
    return _STAR.sub("", _underscore_emphasis(text))


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    chars = set(stripped)
    if "-" in chars and chars <= _RULE_CHARS:
        return True
    return len(stripped) >= 3 and chars <= _STAR_RULE_CHARS and len(chars - {" ", "\t"}) == 1


def _cells(line: str) -> str:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return " · ".join(cell for cell in cells if cell)


def _line(line: str) -> str | None:
    if line.lstrip().startswith(("```", "~~~")) or _is_rule(line):
        return None
    if "|" in line:
        line = _cells(line)
    line = _HEADING.sub("", line, count=1)
    line = _QUOTE.sub("", line, count=1)
    return _BULLET.sub("", line, count=1)


def _balanced(text: str) -> str:
    out: list[str] = []
    opened: int | None = None
    for char in text:
        if char == SNIPPET_START:
            if opened is not None:
                continue
            opened = len(out)
        elif char == SNIPPET_STOP:
            if opened is None:
                continue
            opened = None
        out.append(char)
    if opened is not None:
        del out[opened]
    return "".join(out)


def plain_markdown(text: str | None, limit: int | None = MAX_INPUT_CHARS) -> str:
    if not text:
        return ""
    out = _without_comments(text)[:limit]
    lines = [kept for kept in (_line(line) for line in out.splitlines()) if kept is not None]
    out = "\n".join(lines)
    out = _LINK.sub(r"\1", out)
    out = _REFERENCE.sub(r"\1", out)
    out = _AUTOLINK.sub(r"\1", out)
    out = _HTML_TAG.sub(" ", out)
    parts = out.split("`")
    unclosed = len(parts) % 2 == 0
    out = "".join(
        _emphasis(part) if index % 2 == 0 or (unclosed and index == len(parts) - 1) else part
        for index, part in enumerate(parts)
    )
    return " ".join(_balanced(out).split())
