"""Shared SQL lexical masking — the linear-time, offset-preserving scanner
that recognizes every span DuckDB itself treats as opaque (string literals,
quoted identifiers, dollar-quoted strings, comments) without needing a real
SQL parser.

Moved out of ``app/api/query.py`` (its original home) so ``src/remote_engines
.rewrite_bare_names`` can drive its own literal/comment-aware masking without
importing from ``app/`` — that would be a circular import, since
``app/api/query.py`` already imports from ``src/remote_engines``. This module
has no dependency on either side, so both can import it.

``app/api/query.py`` keeps its original private aliases
(``_scan_and_mask_sql``, ``_UnterminatedSqlLiteralError``,
``_DOLLAR_QUOTE_OPEN_RE``) pointing at the public names here, so every
existing call site and test keeps working unchanged.
"""

from __future__ import annotations

import re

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

