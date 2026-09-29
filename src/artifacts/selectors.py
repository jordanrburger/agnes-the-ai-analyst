"""Comment-thread anchor selectors and the body-length limits enforced on
comment/reply text.

A comment thread is anchored to a *rendered text quote* of one specific
version of one artifact, W3C-annotation style: ``exact`` plus a short
``prefix`` and ``suffix`` of surrounding text so a highlight can be re-found
in the rendered document even when the quote itself occurs more than once.
Threads stay bound to the version they were made on -- there is no
cross-version re-anchoring.

``Selector`` and :func:`validate_body` are ported from KBC Artifact Hub v0.20
(padak/kbc_ai_artifact) src/comments.py (``_validate_body`` renamed
``validate_body``). :func:`text_of_html` and :func:`anchor_present` are new:
the server-side check (spec §8.4) that a thread's ``exact`` quote still
occurs in the version's rendered text, used when a comment is created and
when a reader's client-side highlight needs a server-trusted fallback.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from dataclasses import dataclass

__all__ = [
    "MAX_BODY_CHARS",
    "MAX_CONTEXT_CHARS",
    "MAX_QUOTE_CHARS",
    "MAX_REPLIES_PER_THREAD",
    "MAX_SELECTOR_BYTES",
    "MAX_THREAD_BYTES",
    "Selector",
    "anchor_present",
    "parse_selector",
    "text_of_html",
    "validate_body",
]

#: Longest accepted comment/reply body, in characters.
MAX_BODY_CHARS = 10_000
#: Longest accepted quoted selection, in characters. The review page clips a
#: selection to the same length (``MAX_EXACT`` in ``review-helper.js``).
MAX_QUOTE_CHARS = 2_000
#: Longest accepted ``prefix``/``suffix``. They only disambiguate a repeated
#: quote: the review page sends 32 characters (``CTX``); this leaves room for
#: an assistant quoting a sentence of context through the CLI or MCP tool.
MAX_CONTEXT_CHARS = 512
#: Ceiling on the whole selector object as sent (UTF-8 JSON), unknown keys
#: included -- the three fields at their limits, in 4-byte characters, fit.
MAX_SELECTOR_BYTES = 16 * 1024
#: Aggregate budgets for one persisted thread -- both checked on the way in
#: (so no such record is ever written) and on the way out (so one that
#: somehow exists cannot be expensive to read).
MAX_REPLIES_PER_THREAD = 500
MAX_THREAD_BYTES = 2_000_000

#: `<script>`/`<style>` openers and closers, matched separately per tag name
#: instead of the backreferenced `<(script|style)\b[^>]*>.*?</\1\s*>`: that
#: pattern is quadratic on a script/style an author never closes, because
#: every occurrence of the opener triggers a fresh scan to the end of the
#: document (searching for its own closer) before the whole attempt fails,
#: and `.sub()` then retries at the next occurrence. `create_comment` runs
#: `text_of_html` on the author's WHOLE stored HTML (up to 30 MiB) on every
#: passage comment, before the anchor check. `re` holds the GIL for the
#: whole match, so a worker thread does not help. IGNORECASE is kept as a
#: regex flag (not lowered to `str.casefold()`) so it keeps folding `İ`/`ı`
#: onto `i`.
_SCRIPT_OPEN_RE = re.compile(r"<script\b", re.IGNORECASE)
_SCRIPT_CLOSE_RE = re.compile(r"</script\s*>", re.IGNORECASE)
_STYLE_OPEN_RE = re.compile(r"<style\b", re.IGNORECASE)
_STYLE_CLOSE_RE = re.compile(r"</style\s*>", re.IGNORECASE)


@dataclass
class Selector:
    """W3C-style TextQuoteSelector: the quote plus its surrounding context."""

    exact: str
    prefix: str = ""
    suffix: str = ""

    def to_dict(self) -> dict:
        return {"exact": self.exact, "prefix": self.prefix, "suffix": self.suffix}

    @classmethod
    def from_dict(cls, data: object) -> Selector:
        """Build a selector from an untrusted dict; missing parts become ""."""
        if not isinstance(data, dict):
            return cls(exact="")
        return cls(
            exact=str(data.get("exact") or ""),
            prefix=str(data.get("prefix") or ""),
            suffix=str(data.get("suffix") or ""),
        )


def parse_selector(data: object) -> Selector:
    """Build a passage selector from untrusted input, or raise ``ValueError``.

    Every field is bounded before anything is stored: the comment body has a
    cap, and a selector without one let a two-byte comment persist (and
    every later comment listing return) a quarter-megabyte prefix. Fields
    must be text -- ``str()`` of a nested object would otherwise be stored
    as the quote's context.
    """
    if not isinstance(data, dict):
        raise ValueError("selector must be an object with exact, prefix and suffix")  # noqa: TRY004 - one error type for the caller's 400
    size = len(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))
    if size > MAX_SELECTOR_BYTES:
        raise ValueError(f"selector is too large ({size} bytes, maximum is {MAX_SELECTOR_BYTES})")
    limits = {"exact": MAX_QUOTE_CHARS, "prefix": MAX_CONTEXT_CHARS, "suffix": MAX_CONTEXT_CHARS}
    for name, limit in limits.items():
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"selector.{name} must be text")
        if value is not None and len(value) > limit:
            raise ValueError(f"selector.{name} is too long ({len(value)} characters, maximum is {limit})")
    selector = Selector.from_dict(data)
    if not selector.exact.strip():
        raise ValueError("selector.exact must not be empty")
    return selector


def validate_body(body: str, what: str) -> None:
    """Reject an empty or over-long comment/reply body."""
    if not (body or "").strip():
        raise ValueError(f"{what} body must not be empty")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"{what} body is too long ({len(body)} characters, maximum is {MAX_BODY_CHARS})")


def _normalize(value: str) -> str:
    """Collapse all whitespace runs to a single space, trimmed."""
    return " ".join((value or "").split())


#: Backreference-under-IGNORECASE folds `İ` onto `i` (and Kelvin sign K onto
#: `k`) -- same as a fresh literal match -- but, unlike a fresh match, does
#: NOT fold the Turkish dotless `ı` onto `i`, nor the long s `ſ` onto `s`
#: (checked directly with a real backreference, not guessed at with
#: `str.lower()`/`str.casefold()`: neither reproduces this rule -- see
#: `_tag_name_matches`). `<(script|style)\b[^>]*>.*?</\1\s*>`'s closer relied
#: on this narrow rule: an opener spelled with a Unicode look-alike only
#: pairs with a closer spelled the SAME way (or with an ASCII-case
#: variant), never with the plain-ASCII spelling. Two independent
#: `<script`/`</script>`-shaped searches lose that distinction entirely
#: (both fold every look-alike the same, broad way), so `_valid_tag_spans`
#: groups closers by this narrower equivalence instead.
_BACKREF_FOLD = {"İ": "i", "K": "k"}


def _canonical_tag_name(name: str) -> str:
    return "".join(_BACKREF_FOLD.get(ch, ch.lower() if ch.isascii() else ch) for ch in name)


def _tag_name_matches(captured: str, candidate: str) -> bool:
    """Whether ``candidate`` satisfies a backreference to ``captured`` under
    IGNORECASE -- checked with an actual (tiny, fixed-length) backreference
    match, the ground truth ``_canonical_tag_name`` is cross-checked against
    rather than trusted blindly.
    """
    if len(candidate) != len(captured):
        return False
    pattern = re.compile("(" + re.escape(captured) + ")" + r"\1", re.IGNORECASE)
    return pattern.fullmatch(captured + candidate) is not None


def _valid_tag_spans(
    html: str, open_re: re.Pattern[str], close_re: re.Pattern[str], name_len: int
) -> list[tuple[int, int]]:
    """Every non-overlapping ``<tag ...>...(closer)`` span in ``html``, left
    to right, where the closer's tag name is backreference-equivalent to its
    OWN opener's -- same semantics as the old
    ``<(script|style)\\b[^>]*>.*?</\\1\\s*>``, without its unbounded lazy body.

    Two linear scans, not one search per candidate: every opener occurrence
    and every closer occurrence are each found by a single ``.finditer()``
    over a literal-prefixed pattern (safe -- see the module docstring on
    ``_SCRIPT_OPEN_RE`` for why), then closers are grouped by
    :func:`_canonical_tag_name` so that pairing an opener with its closer is
    a lookup into that ONE group, not a fresh search across all of them.
    Each group keeps a pointer that only moves forward as openers of that
    group are matched in document order, so the total work of advancing
    every group's pointer past a mismatched or already-used closer is
    bounded by the number of closers, summed once -- not once per opener.
    """
    closer_groups: dict[str, list[tuple[int, int, str]]] = {}
    for m in close_re.finditer(html):
        name = html[m.start() + 2 : m.start() + 2 + name_len]
        closer_groups.setdefault(_canonical_tag_name(name), []).append((m.start(), m.end(), name))

    group_pos: dict[str, int] = {}
    spans: list[tuple[int, int]] = []
    consumed_until = 0
    for opener in open_re.finditer(html):
        if opener.start() < consumed_until:
            continue  # inside an already-matched span (this tag type nested in itself)
        gt = html.find(">", opener.end())
        if gt == -1:
            break  # no '>' anywhere after this opener; none after any later one either
        opener_name = html[opener.start() + 1 : opener.end()]
        key = _canonical_tag_name(opener_name)
        candidates = closer_groups.get(key, ())
        idx = group_pos.get(key, 0)
        while idx < len(candidates) and candidates[idx][0] <= gt:
            idx += 1
        while idx < len(candidates) and not _tag_name_matches(opener_name, candidates[idx][2]):
            idx += 1  # safety net: canonical grouping should already guarantee this
        group_pos[key] = idx if idx >= len(candidates) else idx + 1
        if idx >= len(candidates):
            continue
        closer_end = candidates[idx][1]
        spans.append((opener.start(), closer_end))
        consumed_until = closer_end
    return spans


def _strip_script_style(html: str) -> str:
    """``html`` with every ``<script>...</script>``/``<style>...</style>``
    element removed (open tag through close tag, DOTALL body).

    The two tag types' spans are precomputed independently (a `<script>`
    that is never closed does not stop a LATER, separately-closed `<style>`
    from being found -- the backreference in the old pattern made both tag
    names share one pattern, but not their fate) and then merged by
    position, skipping either list's entry when it starts inside a span the
    OTHER type already claimed (one tag type nested in the other).
    """
    script_spans = _valid_tag_spans(html, _SCRIPT_OPEN_RE, _SCRIPT_CLOSE_RE, len("script"))
    style_spans = _valid_tag_spans(html, _STYLE_OPEN_RE, _STYLE_CLOSE_RE, len("style"))
    out = []
    pos = 0
    i = j = 0
    while i < len(script_spans) or j < len(style_spans):
        if j >= len(style_spans) or (i < len(script_spans) and script_spans[i][0] <= style_spans[j][0]):
            chosen = script_spans[i]
            i += 1
        else:
            chosen = style_spans[j]
            j += 1
        if chosen[0] < pos:
            continue
        out.append(html[pos : chosen[0]])
        pos = chosen[1]
    out.append(html[pos:])
    return "".join(out)


def _replace_tags_with_space(value: str) -> str:
    """``value`` with every ``<...>`` tag replaced by a single space.

    Same "``<`` plus the first ``>`` after it, at least one character
    between" scan as :func:`src.artifacts.builder._strip_tags` -- see that
    function's docstring for why a single left-to-right pass is exact.
    """
    out = []
    pos = 0
    cursor = 0
    while True:
        lt = value.find("<", cursor)
        if lt == -1:
            break
        gt = value.find(">", lt + 1)
        if gt == -1:
            break
        if gt == lt + 1:
            cursor = lt + 1
            continue
        out.append(value[pos:lt])
        out.append(" ")
        pos = gt + 1
        cursor = pos
    out.append(value[pos:])
    return "".join(out)


def text_of_html(html: str) -> str:
    """Plain, whitespace-normalised text a reader would see in ``html``.

    ``<script>``/``<style>`` element *content* is dropped first (it is never
    prose a reader saw), every remaining tag is replaced by a space (so
    adjacent inline elements never fuse two words together), entities are
    unescaped, and the result is whitespace-collapsed -- the same rendering
    a comment selector was captured against client-side, so a quote anchored
    in the browser is re-findable here.
    """
    without_script_style = _strip_script_style(html or "")
    detagged = _replace_tags_with_space(without_script_style)
    unescaped = html_lib.unescape(detagged)
    return _normalize(unescaped)


def anchor_present(selector: Selector, text: str) -> bool:
    """Whether ``selector.exact`` still occurs in ``text`` (both normalised).

    Used as the server-side check (spec §8.4) that a thread's quote is still
    anchorable in the version's rendered text -- prefix/suffix are advisory
    context only and are not required to match.
    """
    needle = _normalize(selector.exact)
    if not needle:
        return False
    return needle in _normalize(text)
