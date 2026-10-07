"""Frontmatter parsing shared between the upload endpoint and the
content guardrail.

Lives in ``src/`` so the guardrail module (which has no app dependency) can
import it without creating an ``src/ → app/`` cycle. The upload endpoint
re-imports from here.

Parsing strategy: real YAML first (``yaml.safe_load``), so standard
multi-line forms — folded ``>`` / literal ``|`` block scalars, quoted
multi-line strings — resolve to their actual values instead of the first
line's fragment. Documents that are not valid YAML (e.g. an unquoted
``key: a: b`` line) fall back to the historical line-splitter, so
"YAML-ish" frontmatter that parsed before keeps parsing the same way.
"""

from __future__ import annotations

import yaml


def match_frontmatter(text: str) -> tuple[int, int, int] | None:
    """``(body_start, body_end, match_end)`` for a leading ``---`` frontmatter
    block, or ``None``.

    Replaces ``^---\\s*\\n(.*?)\\n---`` (DOTALL). That pattern is quadratic on
    a run of whitespace after the opener with no closing ``---``: ``\\s*``
    immediately followed by a literal ``\\n`` overlaps on every ``\\n`` INSIDE
    the run (the run is itself ``\\s``), so the engine retries the lazy body
    from every position in it before giving up — 100,000 newlines took over
    20 seconds on this repo's own measurement, quadrupling per doubling. This
    text is a user's own upload (a ``.skill`` file, or any ``*.md`` inside a
    bundle up to 200 MB uncompressed) and ``re`` holds the GIL for the whole
    match, so a worker thread does not help.

    Derivation of the replacement, checked against the regex's own
    backtracking order (right-to-left over the whitespace run) rather than
    assumed: after the literal ``---``, let ``W`` be the maximal run of
    whitespace that follows. The engine tries the LAST ``\\n`` in ``W`` as the
    opener's newline first, then earlier ones — but a candidate consumes that
    ``\\n``, so it can only use a closer STRICTLY AFTER itself; the case where
    a run's very last ``\\n`` is immediately followed by ``---`` does not
    disqualify that ``\\n`` outright, it just means THAT closer is spoken for
    and a later one (if any) must exist instead. Equivalently: a candidate
    succeeds iff it sits strictly before the LAST ``\\n---`` occurrence
    anywhere in the text (``rfind``), and the rightmost such candidate is the
    one actually used — found by fuzzing an earlier draft of this function
    that only checked the single nearest occurrence, which is what a chain of
    several ``---``-delimited blocks disproves.
    """
    if not text.startswith("---"):
        return None
    n = len(text)
    i = 3
    while i < n and text[i].isspace():
        i += 1
    end_of_run = i
    if end_of_run == 3:
        return None  # no whitespace at all after the opener -> no `\n` to match
    last_occurrence = text.rfind("\n---")
    if last_occurrence == -1:
        return None
    opener = None
    for j in range(end_of_run - 1, 2, -1):
        if text[j] == "\n" and j < last_occurrence:
            opener = j
            break
    if opener is None:
        return None
    body_start = opener + 1
    closer = text.find("\n---", body_start)
    return (body_start, closer, closer + 4)


def _coerce(value: object) -> str:
    """Render a YAML scalar the way the legacy string parser would have.

    ``None`` (empty value) → ``""``; booleans keep YAML's lowercase
    spelling; everything else stringifies (dates, ints, floats — and,
    defensively, lists/dicts, which no current consumer reads).
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value.strip()
    return str(value)


def _parse_lines(body: str) -> dict:
    """Legacy line-based fallback — split each line on the first colon."""
    out: dict = {}
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def parse_frontmatter(text: str) -> dict:
    m = match_frontmatter(text)
    if not m:
        return {}
    body_start, body_end, _match_end = m
    body = text[body_start:body_end]
    try:
        data = yaml.safe_load(body)
    except yaml.YAMLError:
        return _parse_lines(body)
    if not isinstance(data, dict):
        # A YAML scalar/list isn't frontmatter; mirror the legacy parser,
        # which yielded {} for colon-less bodies.
        return _parse_lines(body)
    return {str(k).strip(): _coerce(v) for k, v in data.items()}


def frontmatter_body_offset(text: str) -> int:
    """Return the character offset where the body starts (after `---\\n`).

    Zero if the document has no frontmatter. Used by content_check to slice
    off the metadata block before measuring body length.
    """
    m = match_frontmatter(text)
    if not m:
        return 0
    _body_start, _body_end, match_end = m
    return match_end
