"""Shared SQL lexical masking — linear-time, offset-preserving scanners that
blank opaque spans (string literals, quoted identifiers, comments) without
needing a real SQL parser.

Two lexers live here, because two SQL dialects reach them:

* ``scan_and_mask_sql`` follows DuckDB's lexical rules. It backs the strict
  ``/api/query`` SQL guards and moved here verbatim from ``app/api/query.py``,
  which imports it back under its original private names
  (``_scan_and_mask_sql``, ``_UnterminatedSqlLiteralError``), so every
  existing call site and test there keeps working unchanged.
* ``mask_engine_sql`` follows a remote ENGINE's rules (BigQuery GoogleSQL,
  Databricks Spark SQL). It backs ``src/remote_engines.rewrite_bare_names``,
  whose input is SQL the engine — not DuckDB — parses: there ``\\'`` escapes a
  quote and ``"…"`` is a string, so DuckDB's rules desync on it.

This module imports nothing from ``app/`` or ``src/remote_engines``, so both
can import it (``app/api/query.py`` already imports ``src/remote_engines``).
"""

from __future__ import annotations

import re

# DuckDB dollar-quoted string literal opener: `$$` or `$tag$`, where a tag
# must start with a letter/underscore (matching DuckDB's own rule — verified
# empirically: `$1$…$1$` is a parser error, `$tag1$…$tag1$` is not). Anchored
# via `.match(sql, i)` (never `.search`), so this is one bounded attempt per
# `$` encountered, not a scan — no catastrophic backtracking (security
# playbook rule #5: the body has no nested/overlapping quantifiers, so a
# failed match backtracks the trailing `\w*` at most once, linearly).
DOLLAR_QUOTE_OPEN_RE = re.compile(r"\$([A-Za-z_]\w*)?\$")


class UnterminatedSqlLiteralError(ValueError):
    """A quoted span (string literal, quoted identifier, dollar-quoted
    string) or a block comment never closed before end-of-string.

    DuckDB itself refuses every one of these shapes as a parser error
    (`unterminated quoted string` / `unterminated quoted identifier` /
    `unterminated dollar-quoted string` / `unterminated /* comment` —
    verified empirically against 1.5.2), so a query built like this can
    never actually execute. Silently treating "everything after the opening
    delimiter is inside it" would still be wrong for a GUARD, though: it
    would mask whatever real SQL happens to follow the truncated token —
    hiding it from a security check that runs BEFORE DuckDB ever sees the
    statement, on the strength of "DuckDB would reject it anyway" alone.
    Guard call sites (`_mask_sql_for_guard`) turn this into a 400 instead —
    fail closed. The non-security caller (`_mask_sql_noise`, best-effort
    audit-tagging only, never gates access) keeps the old permissive
    "run to end of string" behaviour so a malformed query never crashes
    telemetry.
    """


def scan_and_mask_sql(sql: str, *, mask_comments: bool, strict: bool, mask_literals: bool = True) -> str:
    """One left-to-right, linear-time pass recognizing every span DuckDB
    itself treats as opaque, blanking the ones each caller (``_mask_sql_noise``,
    ``_mask_sql_for_guard``) needs blanked while preserving length and offsets.

    Handles, in priority order at each position (order matters — see below):

    * ``"`` / `` ` `` quoted identifiers — stepped over WITHOUT blanking.
      Never masked, in any mode: an identifier is always a real name (a
      catalog/schema/table qualifier, or an alias), never data. This is the
      one property both call sites below share and the reason this function
      exists in the first place — see ``_mask_sql_for_guard``'s docstring
      for why that distinction is the crux of the #1394 fix.
    * ``'`` single-quoted string literals, with ``''`` escape handling —
      blanked (delimiters included).
    * ``$$…$$`` / ``$tag$…$tag$`` dollar-quoted string literals (DuckDB
      supports these; unlike a single-quoted literal, their body can
      contain an unescaped ``'``) — blanked. Checked BEFORE the plain
      single-quote branch reaches any of its body: a ``'`` inside a
      dollar-quoted span must never be read as opening a *different* string,
      which would desync the rest of the scan (the same class of bug
      documented on ``connectors/internal/access.py``'s escape-string
      regex).
      ``mask_literals=False`` keeps every literal span VISIBLE while still
      stepping over it correctly (so a ``--`` or ``/*`` inside a literal is
      never mistaken for a comment). The qualified-path guards
      (``_bq_guardrail_inputs`` / ``_sf_guardrail_inputs`` /
      ``_kbc_guardrail_inputs``) need exactly that: they must see through a
      comment, but a path-shaped string literal is deliberately still refused
      there — strict-deny on a security boundary, pinned by
      ``tests/test_api_query_rbac_bq_path.py::test_string_literal_matching_bq_path_rejected_403``.
    * ``--`` line comments and nested ``/* */`` block comments — blanked
      only when ``mask_comments`` is true. DuckDB nests block comments
      (verified empirically: ``/* a /* b */ c */`` parses as ONE comment,
      ``/* a /* b */`` alone is a parser error), so the depth counter below
      is required for correctness, not just extra caution — a non-nesting
      scanner would close on the first inner ``*/`` and un-comment real SQL
      that DuckDB itself still treats as commented out.

    ``strict`` — see ``UnterminatedSqlLiteralError``.
    """
    out = list(sql)
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ('"', "`"):
            close = sql.find(ch, i + 1)
            if close == -1:
                if strict:
                    raise UnterminatedSqlLiteralError("unterminated quoted identifier")
                i = n
            else:
                i = close + 1
        elif (
            ch in ("E", "e")
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] in "_$"))
        ):
            # DuckDB E-strings: `E'...'` / `e'...'` accept BACKSLASH escapes
            # on top of the usual `''` (verified against the engine:
            # `SELECT E'\''` yields `'`, and `SELECT E'a\'` is a parser
            # error because the `\'` escapes the quote and the literal
            # never closes). A scanner that ignored the prefix would read
            # `E'\''` as an unterminated literal and refuse a valid query,
            # and would end `E'\'; DROP TABLE x --'` early — exposing text
            # DuckDB itself treats as data. Both mismatches fail CLOSED
            # (a 400/403 on a valid query, never a hidden statement), but
            # false positives are exactly what this masking exists to
            # remove. The identifier guard on the preceding character keeps
            # a trailing `e` of some longer word from starting an E-string.
            j = i + 2
            closed = False
            while j < n:
                if sql[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    closed = True
                    break
                j += 1
            if not closed and strict:
                raise UnterminatedSqlLiteralError("unterminated E-string literal")
            end = j + 1 if closed else n
            if mask_literals:
                for k in range(i, end):
                    out[k] = " "
            i = end
        elif ch == "'":
            j = i + 1
            closed = False
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":  # '' escape
                        j += 2
                        continue
                    closed = True
                    break
                j += 1
            if not closed and strict:
                raise UnterminatedSqlLiteralError("unterminated string literal")
            end = j + 1 if closed else n
            if mask_literals:
                for k in range(i, end):
                    out[k] = " "
            i = end
        elif ch == "$" and (m := DOLLAR_QUOTE_OPEN_RE.match(sql, i)) is not None:
            delim = m.group(0)
            close = sql.find(delim, m.end())
            if close == -1:
                if strict:
                    raise UnterminatedSqlLiteralError("unterminated dollar-quoted string")
                end = n
            else:
                end = close + len(delim)
            if mask_literals:
                for k in range(i, end):
                    out[k] = " "
            i = end
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i)
            j = n if j == -1 else j
            if mask_comments:
                for k in range(i, j):
                    out[k] = " "
            i = j
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if sql[j] == "/" and j + 1 < n and sql[j + 1] == "*":
                    depth += 1
                    j += 2
                elif sql[j] == "*" and j + 1 < n and sql[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            if depth > 0 and strict:
                raise UnterminatedSqlLiteralError("unterminated block comment")
            end = j if depth == 0 else n
            if mask_comments:
                for k in range(i, end):
                    out[k] = " "
            i = end
        else:
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Engine-dialect masking (BigQuery GoogleSQL / Databricks Spark SQL)
# ---------------------------------------------------------------------------

ENGINE_DIALECTS = frozenset({"bigquery", "databricks"})

# String-literal prefixes each engine accepts, lower-cased. BigQuery: raw
# (`r`), bytes (`b`), raw bytes (`rb`/`br`). Spark SQL: raw (`r`), hex (`x`).
_STRING_PREFIXES = {
    "bigquery": frozenset({"r", "b", "rb", "br"}),
    "databricks": frozenset({"r", "x"}),
}


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _string_prefix(sql: str, quote_at: int, prefixes: frozenset[str]) -> str:
    """The literal prefix (lower-cased) directly before ``sql[quote_at]``, or
    ``""``. A prefix is a whole word: the ``r`` of ``color'x'`` is not one."""
    for length in (2, 1):
        start = quote_at - length
        if start < 0:
            continue
        candidate = sql[start:quote_at].lower()
        if candidate in prefixes and (start == 0 or not _is_word_char(sql[start - 1])):
            return candidate
    return ""


def mask_engine_sql(
    sql: str,
    *,
    dialect: str,
    mask_literals: bool = True,
    mask_identifiers: bool = True,
    mask_comments: bool = True,
) -> str:
    """Blank string literals, backticked identifiers and comments as a remote
    ENGINE lexes them, in one linear pass that preserves length and offsets
    (one character blanked per character).

    ``scan_and_mask_sql`` is the wrong lexer for SQL an engine will parse:
    DuckDB ends ``'it\\'s'`` at the backslash-escaped quote and reads ``"…"``
    as an identifier, so on GoogleSQL / Spark SQL it closes literals early and
    blanks the real SQL between them. Rules per ``dialect``:

    * ``'…'`` and ``"…"`` are string literals in both. A backslash escapes the
      next character, so ``\\'`` never closes one. Doubled quotes
      (``'it''s'``) need no special case: closing and reopening at the pair
      blanks exactly the same characters.
    * ``bigquery``: ``'''…'''`` / ``\"\"\"…\"\"\"`` triple-quoted literals, and
      ``r``/``b``/``rb``/``br`` prefixes (any case). A raw literal turns off
      escape PROCESSING, not escaping of the delimiter — ``r'\\'`` is still
      unterminated.
    * ``databricks``: ``r`` (raw) and ``x`` (hex) prefixes. A Spark raw
      literal takes no escapes at all; it ends at the first matching quote.
    * A prefix is blanked with its literal, so it never reads as a bare name.
    * `` `…` `` identifiers: BigQuery honours backslash escapes inside them;
      Spark SQL does not (it doubles the backtick, which scans identically).
    * ``--`` line comments in both. ``#`` line comments in ``bigquery`` only:
      Spark SQL's grammar has no ``#`` comment, so treating one as a comment
      there could only blank text the warehouse actually executes.
    * ``/* */`` block comments: BigQuery closes at the first ``*/`` (no
      nesting); Spark SQL nests them.

    Every opened span must close. An unterminated literal, identifier or
    block comment raises :class:`UnterminatedSqlLiteralError` instead of
    masking to end of string: a lexer that has lost sync would blank real
    SQL, and the caller has a better fallback than that guess.
    """
    if dialect not in ENGINE_DIALECTS:
        raise ValueError(f"unknown engine SQL dialect: {dialect!r}")
    bigquery = dialect == "bigquery"
    prefixes = _STRING_PREFIXES[dialect]
    out = list(sql)
    i, n = 0, len(sql)

    def _blank(start: int, end: int) -> None:
        for k in range(start, end):
            out[k] = " "

    while i < n:
        ch = sql[i]
        if ch == "`":
            j = i + 1
            while j < n and sql[j] != "`":
                j += 2 if bigquery and sql[j] == "\\" else 1
            if j >= n:
                raise UnterminatedSqlLiteralError("unterminated quoted identifier")
            if mask_identifiers:
                _blank(i, j + 1)
            i = j + 1
        elif ch in ("'", '"'):
            prefix = _string_prefix(sql, i, prefixes)
            delim = ch * 3 if bigquery and sql.startswith(ch * 3, i) else ch
            escapes = bigquery or "r" not in prefix
            j = i + len(delim)
            while True:
                if j >= n:
                    raise UnterminatedSqlLiteralError("unterminated string literal")
                if escapes and sql[j] == "\\":
                    j += 2
                elif sql[j] == ch and sql.startswith(delim, j):
                    break
                else:
                    j += 1
            end = j + len(delim)
            if mask_literals:
                _blank(i - len(prefix), end)
            i = end
        elif (ch == "-" and sql.startswith("--", i)) or (bigquery and ch == "#"):
            j = sql.find("\n", i)
            j = n if j == -1 else j
            if mask_comments:
                _blank(i, j)
            i = j
        elif ch == "/" and sql.startswith("/*", i):
            if bigquery:
                close = sql.find("*/", i + 2)
                if close == -1:
                    raise UnterminatedSqlLiteralError("unterminated block comment")
                end = close + 2
            else:
                depth, j = 1, i + 2
                while j < n and depth:
                    if sql.startswith("/*", j):
                        depth += 1
                        j += 2
                    elif sql.startswith("*/", j):
                        depth -= 1
                        j += 2
                    else:
                        j += 1
                if depth:
                    raise UnterminatedSqlLiteralError("unterminated block comment")
                end = j
            if mask_comments:
                _blank(i, end)
            i = end
        else:
            i += 1
    return "".join(out)
