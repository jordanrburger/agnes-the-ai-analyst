from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal, NamedTuple

_DOLLAR_QUOTE_OPEN_RE = re.compile(r"\$(?:[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_\x80-\U0010ffff]*)?\$")
_PARAM_RE = re.compile(r"[$?][0-9](?:_?[0-9])*")
_NUMBER_RE = re.compile(
    r"(?:[0-9](?:_?[0-9])*(?:\.(?:[0-9](?:_?[0-9])*)?)?|\.[0-9](?:_?[0-9])*)(?:[eE][-+]?[0-9](?:_?[0-9])*)?"
)
_IDENT_RE = re.compile(r"[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_$\x80-\U0010ffff]*")
_PLAIN_RUN_RE = re.compile(r"[^A-Za-z0-9_\x80-\U0010ffff.'\"`$?/\-]+")
_NEWLINE_RE = re.compile(r"[\r\n]")
_BLOCK_COMMENT_TOKEN_RE = re.compile(r"/\*|\*/")
_E_STRING_TOKEN_RE = re.compile(r"[\\']")
_DUCKDB_UNICODE_SPACES = frozenset(
    "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u202f\u205f\u2060\u3000\ufeff"
)
_UNICODE_SPACE_RE = re.compile("[" + "".join(sorted(_DUCKDB_UNICODE_SPACES)) + "]")
_UNICODE_SPACE_TO_SPACE = {ord(ch): " " for ch in _DUCKDB_UNICODE_SPACES}
_PRE_PASS_EVENT_RE = re.compile(r"[\"'$]|--")
_DOLLAR_TAG_TAIL_RE = re.compile(r"[A-Za-z0-9_\x80-\U0010ffff]*")
_SQL_SPACE = " \t\n\r\f"
_SQL_HORIZ_SPACE = " \t\f"
_LEX_CACHE_SIZE = 8


def _is_sql_ident_start(ch: str) -> bool:
    return not ch.isascii() or ch.isalpha() or ch == "_"


def _utf8_width(ch: str) -> int:
    code = ord(ch)
    if code < 0x80:
        return 1
    if code < 0x800:
        return 2
    if code < 0x10000:
        return 3
    return 4


def _pre_pass_limit(sql: str) -> int:
    remaining = 0
    for index in range(len(sql) - 1, -1, -1):
        remaining += _utf8_width(sql[index])
        if remaining >= 3:
            return index + 1
    return 0


def _pre_pass_skip(sql: str, start: int, n: int, limit: int) -> int | None:
    ch = sql[start]
    if ch in "\"'":
        k = start + 1
        while True:
            close = sql.find(ch, k)
            if close == -1 or close + 1 >= n:
                return None
            if sql[close + 1] == ch:
                k = close + 2
                continue
            return close + 1
    if ch == "-":
        newline = _NEWLINE_RE.search(sql, start)
        return None if newline is None else newline.start()
    following = sql[start + 1]
    if following != "$" and not _is_sql_ident_start(following):
        return start + 1
    tag_end = _DOLLAR_TAG_TAIL_RE.match(sql, start + 1).end()
    if tag_end >= limit:
        return None
    if sql[tag_end] != "$":
        return tag_end
    tag = sql[start + 1 : tag_end]
    close = sql.find("$" + tag + "$", tag_end)
    if close == -1 or close >= limit:
        return None
    return close + len(tag) + 1


def _replace_unicode_spaces_once(sql: str) -> str:
    n = len(sql)
    limit = _pre_pass_limit(sql)
    pieces: list[str] = []
    pos = 0
    while pos < limit:
        event = _PRE_PASS_EVENT_RE.search(sql, pos)
        if event is None or event.start() >= limit:
            pieces.append(sql[pos:limit].translate(_UNICODE_SPACE_TO_SPACE))
            pos = limit
            break
        start = event.start()
        pieces.append(sql[pos:start].translate(_UNICODE_SPACE_TO_SPACE))
        resume = _pre_pass_skip(sql, start, n, limit)
        if resume is None:
            pos = start
            break
        pieces.append(sql[start:resume])
        pos = resume
    pieces.append(sql[pos:])
    return "".join(pieces)


@lru_cache(maxsize=_LEX_CACHE_SIZE)
def _duckdb_parser_view(sql: str) -> str:
    if _UNICODE_SPACE_RE.search(sql) is None:
        return sql
    view = sql
    while True:
        replaced = _replace_unicode_spaces_once(view)
        if replaced == view:
            return view
        view = replaced


class DuckdbSqlSpan(NamedTuple):
    kind: Literal["identifier", "literal", "comment"]
    start: int
    end: int
    closed: bool
    unterminated_message: str


class DuckdbLexed(NamedTuple):
    text: str
    spans: tuple[DuckdbSqlSpan, ...]


def _quoted_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    close = sql.find(sql[i], i + 1)
    if close == -1:
        return DuckdbSqlSpan("identifier", i, n, False, "unterminated quoted identifier")
    return DuckdbSqlSpan("identifier", i, close + 1, True, "")


def _string_continuation(sql: str, k: int, n: int) -> int | None:
    while k < n:
        if sql[k] in _SQL_HORIZ_SPACE:
            k += 1
        elif sql.startswith("--", k):
            newline = _NEWLINE_RE.search(sql, k)
            k = n if newline is None else newline.start()
        else:
            break
    if k >= n or sql[k] not in "\r\n":
        return None
    k += 1
    while k < n:
        if sql[k] in _SQL_SPACE:
            k += 1
        elif sql.startswith("--", k):
            newline = _NEWLINE_RE.search(sql, k)
            if newline is None:
                return None
            k = newline.end()
        else:
            break
    if k < n and sql[k] == "'":
        return k + 1
    return None


def _e_string_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    j = i + 2
    while (token := _E_STRING_TOKEN_RE.search(sql, j)) is not None:
        j = token.start()
        if sql[j] == "\\":
            if j + 1 >= n:
                break
            j += 2
        elif sql.startswith("''", j):
            j += 2
        elif (continued := _string_continuation(sql, j + 1, n)) is not None:
            j = continued
        else:
            return DuckdbSqlSpan("literal", i, j + 1, True, "")
    return DuckdbSqlSpan("literal", i, n, False, "unterminated E-string literal")


def _string_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    j = i + 1
    while (close := sql.find("'", j)) != -1:
        if not sql.startswith("''", close):
            return DuckdbSqlSpan("literal", i, close + 1, True, "")
        j = close + 2
    return DuckdbSqlSpan("literal", i, n, False, "unterminated string literal")


def _dollar_span(sql: str, i: int, n: int, delim: str) -> DuckdbSqlSpan:
    close = sql.find(delim, i + len(delim))
    if close == -1:
        return DuckdbSqlSpan("literal", i, n, False, "unterminated dollar-quoted string")
    return DuckdbSqlSpan("literal", i, close + len(delim), True, "")


def _block_comment_span(sql: str, i: int, n: int) -> DuckdbSqlSpan:
    depth = 1
    j = i + 2
    while depth:
        token = _BLOCK_COMMENT_TOKEN_RE.search(sql, j)
        if token is None:
            return DuckdbSqlSpan("comment", i, n, False, "unterminated block comment")
        depth += 1 if token.group(0) == "/*" else -1
        j = token.end()
    return DuckdbSqlSpan("comment", i, j, True, "")


def _skip_number(sql: str, number: re.Match[str]) -> int:
    end = number.end()
    if sql.startswith(".", end - 1) and sql.startswith(".", end) and not number.group(0).startswith("."):
        return end - 1
    return end


@lru_cache(maxsize=_LEX_CACHE_SIZE)
def duckdb_lex(sql: str, *, backtick_identifiers: bool = False) -> DuckdbLexed:
    lexed = _duckdb_parser_view(sql)
    spans: list[DuckdbSqlSpan] = []
    i, n = 0, len(lexed)
    while i < n:
        ch = lexed[i]
        span = None
        if (plain := _PLAIN_RUN_RE.match(lexed, i)) is not None:
            i = plain.end()
        elif ch == '"' or (ch == "`" and backtick_identifiers):
            span = _quoted_span(lexed, i, n)
        elif ch in ("E", "e") and lexed.startswith("'", i + 1):
            span = _e_string_span(lexed, i, n)
        elif ch == "'":
            span = _string_span(lexed, i, n)
        elif (ident := _IDENT_RE.match(lexed, i)) is not None:
            i = ident.end()
        elif lexed.startswith("..", i):
            i += 2
        elif (number := _NUMBER_RE.match(lexed, i)) is not None:
            i = _skip_number(lexed, number)
        elif ch in "$?" and (param := _PARAM_RE.match(lexed, i)) is not None:
            i = param.end()
        elif ch == "$" and (opener := _DOLLAR_QUOTE_OPEN_RE.match(lexed, i)) is not None:
            span = _dollar_span(lexed, i, n, opener.group(0))
        elif lexed.startswith("--", i):
            newline = _NEWLINE_RE.search(lexed, i)
            span = DuckdbSqlSpan("comment", i, n if newline is None else newline.start(), True, "")
        elif lexed.startswith("/*", i):
            span = _block_comment_span(lexed, i, n)
        else:
            i += 1
        if span is not None:
            spans.append(span)
            i = span.end
    return DuckdbLexed(lexed, tuple(spans))


def duckdb_sql_spans(sql: str, *, backtick_identifiers: bool = False) -> list[DuckdbSqlSpan]:
    return list(duckdb_lex(sql, backtick_identifiers=backtick_identifiers).spans)
