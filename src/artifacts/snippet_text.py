from __future__ import annotations

import re

_FENCE = re.compile(r"^\s*(?:```|~~~).*$", re.MULTILINE)
_RULE = re.compile(r"^\s*(?:[-*_][ \t]*){3,}$", re.MULTILINE)
_TABLE_DIVIDER = re.compile(r"^\s*\|?(?:[ \t]*:?-+:?[ \t]*\|?)+\s*$", re.MULTILINE)
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.MULTILINE)
_QUOTE = re.compile(r"^[ \t]*>+[ \t]?", re.MULTILINE)
_BULLET = re.compile(r"^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?", re.MULTILINE)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_REFERENCE = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", re.DOTALL)
_EMPHASIS = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_STRIKE = re.compile(r"~~(.+?)~~", re.DOTALL)
_CODE = re.compile(r"`+([^`]*)`+")
_LEFTOVER = re.compile(r"\*\*|__|~~|`")
_PIPE_ROW = re.compile(r"^.*\|.*$", re.MULTILINE)


def _row(match: re.Match[str]) -> str:
    cells = [cell.strip() for cell in match.group(0).strip().strip("|").split("|")]
    return " · ".join(cell for cell in cells if cell)


def plain_markdown(text: str | None) -> str:
    if not text:
        return ""
    out = _HTML_COMMENT.sub(" ", text)
    out = _FENCE.sub(" ", out)
    out = _TABLE_DIVIDER.sub(" ", out)
    out = _RULE.sub(" ", out)
    out = _PIPE_ROW.sub(_row, out)
    out = _HEADING.sub("", out)
    out = _QUOTE.sub("", out)
    out = _BULLET.sub("", out)
    out = _IMAGE.sub(r"\1", out)
    out = _LINK.sub(r"\1", out)
    out = _REFERENCE.sub(r"\1", out)
    out = _AUTOLINK.sub(r"\1", out)
    out = _HTML_TAG.sub(" ", out)
    out = _CODE.sub(r"\1", out)
    out = _STRONG.sub(r"\2", out)
    out = _STRIKE.sub(r"\1", out)
    out = _EMPHASIS.sub(r"\1", out)
    out = _LEFTOVER.sub("", out)
    return " ".join(out.split())
