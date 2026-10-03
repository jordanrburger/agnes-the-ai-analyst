"""Engine-dialect SQL lexical masking — a linear-time, offset-preserving
scanner that blanks opaque spans (string literals, quoted identifiers,
comments) without needing a real SQL parser.

``mask_engine_sql`` follows a remote ENGINE's own lexical rules (BigQuery
GoogleSQL, Databricks Spark SQL). It backs ``src/remote_engines.rewrite_bare_
names``, whose input is SQL the engine — not DuckDB — parses: there ``\\'``
escapes a quote and ``"…"`` is a string, so DuckDB's own masking rules (the
separate, stricter guard lexer in ``app/api/query.py``, used for the
``/api/query`` SQL blocklist and column/path guards) would desync on it.
The two lexers stay apart because they answer to different grammars, not
because of any code-sharing constraint — this module imports nothing from
``app/`` or ``src/remote_engines``, so both can import it.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Engine-dialect masking (BigQuery GoogleSQL / Databricks Spark SQL)
# ---------------------------------------------------------------------------


class UnterminatedSqlLiteralError(ValueError):
    """A quoted span (string literal, quoted identifier) or a block comment
    never closed before end-of-string, per the target engine's own lexical
    rules. A lexer that has lost sync would blank real SQL, so the caller
    gets this instead of a silent "run to end of string" guess.
    """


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

    DuckDB's own guard lexer (``app/api/query.py``) is the wrong lexer for SQL
    an engine will parse: it ends ``'it\\'s'`` at the backslash-escaped quote
    and reads ``"…"`` as an identifier, so on GoogleSQL / Spark SQL it closes
    literals early and blanks the real SQL between them. Rules per ``dialect``:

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
      there could only blank text the warehouse actually executes. Both
      dialects end a line comment at the first ``\\r`` OR ``\\n``. Spark SQL
      additionally continues the comment past a ``\\`` immediately followed
      by ``\\n`` (not ``\\r\\n``) onto the next line, per its grammar.
    * ``/* */`` block comments: BigQuery closes at the first ``*/`` (no
      nesting); Spark SQL nests them. Spark lexes ``/*+ … */`` as a hint
      token, not a comment, so ``databricks`` never enters comment mode on
      one — its contents (including a table name) stay ordinary SQL.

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
            j = i + (1 if ch == "#" else 2)
            if bigquery:
                while j < n and sql[j] not in ("\r", "\n"):
                    j += 1
            else:
                # Spark SIMPLE_COMMENT: '--' ('\\\n' | ~[\r\n])* '\r'? '\n'?
                # — a backslash immediately followed by '\n' (not '\r\n')
                # continues the comment onto the next line.
                while j < n and sql[j] not in ("\r", "\n"):
                    if sql[j] == "\\" and j + 1 < n and sql[j + 1] == "\n":
                        j += 2
                    else:
                        j += 1
            if mask_comments:
                _blank(i, j)
            i = j
        elif not bigquery and sql.startswith("/*+", i):
            # Spark lexes '/*+ ... */' as a hint token (HENT_START), not a
            # comment: its contents are ordinary tokens (a quote inside
            # opens a real string literal), so just skip past the marker
            # and let the normal scan continue — never enter comment mode.
            i += 3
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


def strip_trailing_statement_separator(body: str, masked: str, *, separator: str = ";") -> str:
    """Blank the LAST *separator* character in *masked*, if it is the final
    non-whitespace character, from *body* — tolerating exactly one trailing
    statement terminator as a formatting habit rather than a second
    statement.

    *masked* must be a length-preserving masked copy of *body* (comments
    and/or literals blanked, per whichever lexer the caller's dialect needs —
    see ``mask_engine_sql`` or the DuckDB guard scanner in
    ``app/api/query.py``), so an index into *masked* indexes *body* directly.
    Blanking with a space rather than deleting keeps that true for a caller
    that re-masks or re-indexes the result afterwards.

    Naively removing the LAST ``;`` in the raw text picks the one inside a
    trailing comment (``SELECT 1; -- note;``), leaving the real terminator in
    place and the statement wrongly refused as multi-statement — this is why
    the caller must pass a comment-masked copy rather than call
    ``str.rstrip``/``rfind`` on *body* itself.
    """
    i = len(masked) - 1
    while i >= 0 and masked[i].isspace():
        i -= 1
    if i >= 0 and masked[i] == separator:
        return body[:i] + " " + body[i + 1 :]
    return body


def terminate_subquery_body(body: str) -> str:
    """Guarantee *body* ends with a newline before it is embedded as
    ``SELECT ... FROM (<body>) AS alias`` (or ``COUNT(*) FROM (<body>) ...``).

    A guard that tolerates one trailing statement terminator inside a
    trailing line comment (``SELECT 1 -- generated;``) blanks only the
    terminator, not the comment itself — the comment still runs to the next
    newline. Embedding that body on the SAME line as the wrapper's closing
    paren and any suffix (``) AS _cnt``, ``) AS _q LIMIT n``) puts the
    closing paren and suffix INSIDE the still-open comment, where they are
    inert and the wrapped statement fails as a backend syntax error instead
    of running the accepted query. A trailing newline is always safe to add:
    it is whitespace, so it cannot change the meaning of a body that had no
    trailing comment.
    """
    return body if body.endswith("\n") else body + "\n"


def strip_one_trailing_semicolon(sql: str) -> str:
    """``sql`` without a single trailing statement terminator.

    A terminator is legal at the top level of every engine Agnes talks to and
    fatal the moment the statement is embedded — ``SELECT * FROM (<body>) AS
    _q LIMIT n`` is a syntax error if ``<body>`` ends in ``;``. Six call sites
    need the same one-character rule: the ``SELECT``-only validators
    (``app/api/query.py``, ``src/remote_query.py`` ×2) so a terminator is not
    read as a second statement, and the subquery wrappers
    (``src/remote_query.py:register_bq``, ``connectors/databricks/remote.py``,
    ``connectors/internal/access.py``, ``cli/mcp/server.py``) so it is gone
    before the embed.

    It exists because those sites were first written as five separate copies
    of the rule, in two slightly different idioms — and the sixth,
    ``cli/mcp/server.py``'s ``query_local``, was missed, so the MCP tool an
    agent reaches for kept raising a raw DuckDB ``ParserException`` on exactly
    the input the other five had learned to accept. One helper, so a seventh
    embed site is a one-line call rather than a rediscovery.

    Exactly ONE terminator is removed. ``SELECT 1;;`` keeps a ``;`` and is
    still refused as multi-statement by the validators — the guards must not
    become loopable.
    """
    body = sql.rstrip()
    return body[:-1] if body.endswith(";") else body
