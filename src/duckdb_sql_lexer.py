"""Where DuckDB's own parser splits a SQL statement into code, string
literals, quoted identifiers and comments. Access checks that read SQL as text
use these spans, so they see the statement DuckDB executes."""

from __future__ import annotations

import re
from typing import Literal, NamedTuple

_DOLLAR_QUOTE_OPEN_RE = re.compile(r"\$(?:[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_\x80-\U0010ffff]*)?\$")
_PARAM_RE = re.compile(r"[$?][0-9](?:_?[0-9])*")
_NUMBER_RE = re.compile(
    r"(?:[0-9](?:_?[0-9])*(?:\.(?:[0-9](?:_?[0-9])*)?)?|\.[0-9](?:_?[0-9])*)(?:[eE][-+]?[0-9](?:_?[0-9])*)?"
)
_DUCKDB_UNICODE_SPACES = frozenset(
    "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u202f\u205f\u2060\u3000\ufeff"
)


_E2_UNICODE_SPACE_TAILS = frozenset(
    [(0x80, tail) for tail in range(0x80, 0x8C)] + [(0x80, 0xAF), (0x81, 0x9F), (0x81, 0xA0)]
)


def _is_sql_ident_start(ch: str) -> bool:
    return not ch.isascii() or ch.isalpha() or ch == "_"


def _is_sql_ident_cont(ch: str) -> bool:
    return _is_sql_ident_start(ch) or "0" <= ch <= "9" or ch == "$"


def _is_dollar_tag_first_byte(b: int) -> bool:
    return 65 <= b <= 90 or 97 <= b <= 122 or b == 95 or b >= 0x80


def _is_dollar_tag_byte(b: int) -> bool:
    return _is_dollar_tag_first_byte(b) or 48 <= b <= 57


def _duckdb_unicode_space_offsets(data: bytes) -> list[int]:
    n = len(data)
    found: list[int] = []
    pos = 0
    state = "regular"
    quote = 0
    tag = b""
    while True:
        if state == "regular":
            state = "end"
            while pos + 2 < n:
                b = data[pos]
                if b == 0xC2 and data[pos + 1] == 0xA0:
                    found.append(pos)
                if b == 0xE2:
                    if (data[pos + 1], data[pos + 2]) in _E2_UNICODE_SPACE_TAILS:
                        found.append(pos)
                elif b == 0xE3:
                    if data[pos + 1] == 0x80 and data[pos + 2] == 0x80:
                        found.append(pos)
                elif b == 0xEF:
                    if data[pos + 1] == 0xBB and data[pos + 2] == 0xBF:
                        found.append(pos)
                elif b in (0x22, 0x27):
                    quote = b
                    pos += 1
                    state = "quotes"
                    break
                elif b == 0x24 and (data[pos + 1] == 0x24 or _is_dollar_tag_first_byte(data[pos + 1])):
                    pos += 1
                    start = pos
                    state = "end"
                    while pos + 2 < n:
                        if data[pos] == 0x24:
                            tag = data[start:pos]
                            state = "dollar"
                            break
                        if not _is_dollar_tag_byte(data[pos]):
                            state = "regular"
                            break
                        pos += 1
                    break
                elif b == 0x2D and data[pos + 1] == 0x2D:
                    state = "comment"
                    break
                pos += 1
        elif state == "quotes":
            state = "end"
            while pos + 1 < n:
                if data[pos] == quote:
                    if data[pos + 1] == quote:
                        pos += 2
                        continue
                    pos += 1
                    state = "regular"
                    break
                pos += 1
        elif state == "dollar":
            state = "end"
            size = len(tag)
            while pos + 2 < n:
                if (
                    data[pos] == 0x24
                    and n - (pos + 1) >= size + 1
                    and data[pos + size + 1] == 0x24
                    and data[pos + 1 : pos + 1 + size] == tag
                ):
                    pos += size + 1
                    state = "regular"
                    break
                pos += 1
        elif state == "comment":
            state = "end"
            while pos < n:
                if data[pos] in (0x0A, 0x0D):
                    state = "regular"
                    break
                pos += 1
        else:
            return found


def _duckdb_parser_view(sql: str) -> str:
    if not any(ch in _DUCKDB_UNICODE_SPACES for ch in sql):
        return sql
    view = sql
    while True:
        data = view.encode("utf-8", "surrogatepass")
        offsets = set(_duckdb_unicode_space_offsets(data))
        if not offsets:
            return view
        chars = list(view)
        byte_at = 0
        for index, ch in enumerate(chars):
            if byte_at in offsets:
                chars[index] = " "
            byte_at += len(ch.encode("utf-8", "surrogatepass"))
        view = "".join(chars)


class DuckdbSqlSpan(NamedTuple):
    kind: Literal["identifier", "literal", "comment"]
    start: int
    end: int
    closed: bool
    unterminated_message: str


def _quoted_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    close = sql.find(sql[i], i + 1)
    if close == -1:
        return DuckdbSqlSpan("identifier", i, n, False, "unterminated quoted identifier")
    return DuckdbSqlSpan("identifier", i, close + 1, True, "")


def _string_span(sql: str, i: int, n: int, *, backslash_escapes: bool) -> DuckdbSqlSpan:
    j = i + 2 if backslash_escapes else i + 1
    while j < n:
        if backslash_escapes and sql[j] == "\\" and j + 1 < n:
            j += 2
            continue
        if sql[j] == "'":
            if j + 1 < n and sql[j + 1] == "'":
                j += 2
                continue
            return DuckdbSqlSpan("literal", i, j + 1, True, "")
        j += 1
    message = "unterminated E-string literal" if backslash_escapes else "unterminated string literal"
    return DuckdbSqlSpan("literal", i, n, False, message)


def _dollar_span(sql: str, i: int, n: int, delim: str) -> DuckdbSqlSpan:
    close = sql.find(delim, i + len(delim))
    if close == -1:
        return DuckdbSqlSpan("literal", i, n, False, "unterminated dollar-quoted string")
    return DuckdbSqlSpan("literal", i, close + len(delim), True, "")


def _block_comment_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    depth = 1
    j = i + 2
    while j < n and depth > 0:
        if sql.startswith("/*", j):
            depth += 1
            j += 2
        elif sql.startswith("*/", j):
            depth -= 1
            j += 2
        else:
            j += 1
    if depth:
        return DuckdbSqlSpan("comment", i, n, False, "unterminated block comment")
    return DuckdbSqlSpan("comment", i, j, True, "")


def _skip_number(sql: str, number: re.Match[str]) -> int:
    end = number.end()
    if sql.startswith(".", end - 1) and sql.startswith(".", end) and not number.group(0).startswith("."):
        return end - 1
    return end


def duckdb_sql_spans(sql: str) -> list[DuckdbSqlSpan]:
    lexed = _duckdb_parser_view(sql)
    spans: list[DuckdbSqlSpan] = []
    i, n = 0, len(lexed)
    while i < n:
        ch = lexed[i]
        span = None
        if ch in ('"', "`"):
            span = _quoted_span(lexed, i, n)
        elif ch in ("E", "e") and lexed.startswith("'", i + 1):
            span = _string_span(lexed, i, n, backslash_escapes=True)
        elif ch == "'":
            span = _string_span(lexed, i, n, backslash_escapes=False)
        elif _is_sql_ident_start(ch):
            i += 1
            while i < n and _is_sql_ident_cont(lexed[i]):
                i += 1
        elif lexed.startswith("..", i):
            i += 2
        elif (number := _NUMBER_RE.match(lexed, i)) is not None:
            i = _skip_number(lexed, number)
        elif ch in "$?" and (param := _PARAM_RE.match(lexed, i)) is not None:
            i = param.end()
        elif ch == "$" and (opener := _DOLLAR_QUOTE_OPEN_RE.match(lexed, i)) is not None:
            span = _dollar_span(lexed, i, n, opener.group(0))
        elif lexed.startswith("--", i):
            j = i + 2
            while j < n and lexed[j] not in "\r\n":
                j += 1
            span = DuckdbSqlSpan("comment", i, j, True, "")
        elif lexed.startswith("/*", i):
            span = _block_comment_span(lexed, i, n)
        else:
            i += 1
        if span is not None:
            spans.append(span)
            i = span.end
    return spans
