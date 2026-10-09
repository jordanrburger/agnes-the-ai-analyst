from __future__ import annotations

import re

_EVENT_RE = re.compile(r"['\"`#]|--|/\*")
_NEWLINE_RE = re.compile(r"[\r\n]")
_SINGLE_LINE_BODY = {
    quote: re.compile(rf"[^{quote}\\\r\n]*(?:\\(?:\r\n|[\s\S])[^{quote}\\\r\n]*)*") for quote in ("'", '"', "`")
}
_TRIPLE_BODY = {
    quote: re.compile(rf"[^{quote}\\]*(?:(?:\\[\s\S]|{quote}(?!{quote}{quote}))[^{quote}\\]*)*") for quote in ("'", '"')
}


def _quoted_end(sql: str, start: int, n: int) -> int:
    quote = sql[start]
    if quote != "`" and sql.startswith(quote * 3, start):
        body_end = _TRIPLE_BODY[quote].match(sql, start + 3).end()
        return body_end + 3 if sql.startswith(quote * 3, body_end) else n
    body_end = _SINGLE_LINE_BODY[quote].match(sql, start + 1).end()
    return body_end + 1 if body_end < n and sql[body_end] == quote else n


def googlesql_hidden_spans(sql: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    n = len(sql)
    i = 0
    while (event := _EVENT_RE.search(sql, i)) is not None:
        start = event.start()
        token = event.group(0)
        if token in ("#", "--"):
            newline = _NEWLINE_RE.search(sql, start)
            end = n if newline is None else newline.start()
        elif token == "/*":
            close = sql.find("*/", start + 2)
            end = n if close == -1 else close + 2
        else:
            end = _quoted_end(sql, start, n)
            if token == "`":
                i = end
                continue
        if spans and spans[-1][1] == start:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))
        i = end
    return spans
