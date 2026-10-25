from __future__ import annotations

import re

import duckdb

_LINE_CONTEXT_RE = re.compile(r"\n\nLINE (\d+): ([^\n]*\n *\^)\Z")


def error_without_prefix(exc: duckdb.Error, prefix: str, body: str) -> duckdb.Error:
    lines = prefix.count("\n")
    message = str(exc)
    match = _LINE_CONTEXT_RE.search(message)
    if match is None or int(match.group(1)) <= lines:
        return exc
    line = int(match.group(1)) - lines
    if line > len(body.splitlines()):
        return type(exc)(message[: match.start()])
    return type(exc)(f"{message[: match.start()]}\n\nLINE {line}: {match.group(2)}")


def explain(conn, sql: str, params=None) -> list:
    prefix = "EXPLAIN\n"
    try:
        planned = conn.execute(prefix + sql, params) if params else conn.execute(prefix + sql)
        return planned.fetchall()
    except duckdb.Error as exc:
        unwrapped = error_without_prefix(exc, prefix, sql)
        if unwrapped is exc:
            raise
        raise unwrapped from exc
