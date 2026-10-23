"""Whether the browser editor can open a Markdown document.

The server-side twin of ``findRefusal`` in
``web/src/features/artifact-editor/guard.ts`` (with ``opaque.ts`` and the front
matter split of ``frontMatter.ts``). Both read the shared cases in
``tests/fixtures/artifact_editor_editability.json``, so the two cannot drift.
The editor's separate round-trip check, which needs the editor itself, is not
mirrored here.
"""

from __future__ import annotations

import re

REASON_HTML = "html"
REASON_ENTITY = "entity"
REASON_FOOTNOTE = "footnote"

REASON_TEXT = {
    REASON_HTML: "it uses HTML inside its text",
    REASON_ENTITY: "it writes special characters as codes (such as &copy;)",
    REASON_FOOTNOTE: "it has footnotes",
}

_WS = " \\t\\n\\r\\f\\v\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff"
_S = f"[{_WS}]"
_ANY = "[^\\n\\r\\u2028\\u2029]"

_BLOCK_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|"
    "fieldset|figcaption|figure|footer|form|frame|frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|"
    "main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|"
    "title|tr|track|ul"
)

_FENCE = re.compile(f"^[ \\t>]*(`{{3,}}|~{{3,}})({_ANY}*)\\Z")
_AUTOLINK = re.compile(f"<(?:[A-Za-z][A-Za-z0-9+.-]{{1,31}}:[^{_WS}<>]*|[^{_WS}@<>]+@[^{_WS}@<>]+)>")
_HTML_TAG = re.compile(f"</?[A-Za-z][A-Za-z0-9-]*(?:{_S}[^<>]*)?/?>|<!--|<![A-Za-z]|<\\?")
_ENTITY = re.compile("&(?!(?:amp|lt|gt);)(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
_FOOTNOTE = re.compile("(?:^|(?<=[\\n\\r\\u2028\\u2029]))[ \\t]{0,3}\\[\\^[^\\]" + _WS + "]+\\]:")
_BLANK = re.compile("^[ \\t]*\\Z")

_HTML_STARTS: list[tuple[re.Pattern[str], re.Pattern[str] | None, bool]] = [
    (
        re.compile(f"^<(?:script|pre|style|textarea)(?:{_S}|>|\\Z)", re.IGNORECASE),
        re.compile("</(?:script|pre|style|textarea)>", re.IGNORECASE),
        True,
    ),
    (re.compile("^<!--"), re.compile("-->"), True),
    (re.compile("^<\\?"), re.compile("\\?>"), True),
    (re.compile("^<!\\[CDATA\\["), re.compile("\\]\\]>"), True),
    (re.compile("^<![A-Za-z]"), re.compile(">"), True),
    (re.compile(f"^</?(?:{_BLOCK_TAGS})(?:{_S}|/?>|\\Z)", re.IGNORECASE), None, True),
    (
        re.compile(
            f"^(?:<[A-Za-z][A-Za-z0-9-]*(?:{_S}+[A-Za-z_:][A-Za-z0-9_:.-]*"
            f"(?:{_S}*={_S}*(?:[^{_WS}\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*{_S}*/?>"
            f"|</[A-Za-z][A-Za-z0-9-]*{_S}*>){_S}*\\Z"
        ),
        None,
        False,
    ),
]

_MERMAID_FENCE = re.compile(f"^(`{{3,}}|~{{3,}})[ \\t]*mermaid(?:[ \\t]{_ANY}*)?\\Z", re.IGNORECASE)
_FRONT_MATTER = re.compile("^---[ \\t]*\\n([\\s\\S]*?)\\n---[ \\t]*(?:\\n|\\Z)")
_LEADING_BLANK_LINES = re.compile("^(?:[ \\t]*\\n)*")


def _html_start(line: str, after_blank: bool) -> re.Pattern[str] | None | bool:
    for test, end, interrupts in _HTML_STARTS:
        if test.search(line) and (interrupts or after_blank):
            return end if end is not None else True
    return False


def _consume_at(lines: list[str], index: int, after_blank: bool) -> int | None:
    first = lines[index]
    fence = _MERMAID_FENCE.match(first)
    if fence:
        mark = fence.group(1)[0]
        closing = re.compile(f"^{'`' if mark == '`' else '~'}{{{len(fence.group(1))},}}[ \\t]*\\Z")
        end = index + 1
        while end < len(lines) and not closing.match(lines[end]):
            end += 1
        return min(end + 1, len(lines)) - index
    start = _html_start(first, after_blank)
    if start is False:
        return None
    end = index
    if isinstance(start, re.Pattern):
        while end < len(lines) and not start.search(lines[end]):
            end += 1
        return min(end + 1, len(lines)) - index
    while end + 1 < len(lines) and not _BLANK.match(lines[end + 1]):
        end += 1
    return end + 1 - index


def _is_closing_fence(line: str, mark: str, length: int) -> bool:
    match = _FENCE.match(line)
    if not match:
        return False
    fence = match.group(1)
    return fence[0] == mark and len(fence) >= length and bool(_BLANK.match(match.group(2)))


def _prose_lines(body: str) -> list[str]:
    lines = body.split("\n")
    prose: list[str] = []
    i = 0
    after_blank = True
    while i < len(lines):
        line = lines[i]
        consumed = _consume_at(lines, i, after_blank)
        if consumed:
            i += consumed
            after_blank = False
            continue
        fence = _FENCE.match(line)
        if fence:
            mark = fence.group(1)[0]
            length = len(fence.group(1))
            if not (mark == "`" and "`" in fence.group(2)):
                end = i + 1
                while end < len(lines) and not _is_closing_fence(lines[end], mark, length):
                    end += 1
                i = end + 1
                after_blank = False
                continue
        prose.append(line)
        after_blank = bool(_BLANK.match(line))
        i += 1
    return prose


def _code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "`":
            i += 1
            continue
        run = 1
        while i + run < n and text[i + run] == "`":
            run += 1
        j = i + run
        end = -1
        while j < n:
            if text[j] != "`":
                j += 1
                continue
            close = 1
            while j + close < n and text[j + close] == "`":
                close += 1
            if close == run:
                end = j + close
                break
            j += close
        if end < 0:
            i += run
        else:
            spans.append((i, end))
            i = end
    return spans


def _without_code_spans(text: str) -> str:
    result: list[str] = []
    last = 0
    for start, end in _code_spans(text):
        result.append(text[last:start] + " ")
        last = end
    result.append(text[last:])
    return "".join(result)


def _body_of(markdown: str) -> str:
    text = markdown.replace("\r\n", "\n")
    match = _FRONT_MATTER.match(text)
    rest = text[match.end() :] if match else text
    return _LEADING_BLANK_LINES.sub("", rest, count=1)


def _find_refusal(body: str) -> str | None:
    prose = "\n".join(_prose_lines(body))
    text = "\n\n".join(_without_code_spans(part) for part in re.split("\\n[ \\t]*\\n", prose))
    text = re.sub("\\\\[<&]", " ", text)
    if _HTML_TAG.search(_AUTOLINK.sub(" ", text)):
        return REASON_HTML
    if _ENTITY.search(text):
        return REASON_ENTITY
    if _FOOTNOTE.search(text):
        return REASON_FOOTNOTE
    return None


def editor_editability(markdown: str) -> tuple[bool, str | None]:
    reason = _find_refusal(_body_of(markdown))
    return reason is None, reason
