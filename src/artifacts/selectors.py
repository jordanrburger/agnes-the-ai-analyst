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

import functools
import html as html_lib
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser

__all__ = [
    "MAX_BODY_CHARS",
    "MAX_CONTEXT_CHARS",
    "MAX_QUOTE_CHARS",
    "MAX_REPLIES_PER_THREAD",
    "MAX_SELECTOR_BYTES",
    "MAX_THREAD_BYTES",
    "Selector",
    "anchor_present",
    "anchorable_text_of_html",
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


def _closer_groups(html: str, close_re: re.Pattern[str], name_len: int) -> dict[str, list[tuple[int, int, str]]]:
    """Every closer occurrence in ``html``, grouped by :func:`_canonical_tag_name`
    and kept in document order within each group -- one ``.finditer()`` over
    a literal-prefixed pattern (safe; see the module docstring on
    ``_SCRIPT_OPEN_RE``), computed once per tag type and shared across every
    :func:`_next_tag_span` call for that type, so pairing an opener with its
    closer is a lookup into one group rather than a fresh search across all
    of them.
    """
    groups: dict[str, list[tuple[int, int, str]]] = {}
    for m in close_re.finditer(html):
        name = html[m.start() + 2 : m.start() + 2 + name_len]
        groups.setdefault(_canonical_tag_name(name), []).append((m.start(), m.end(), name))
    return groups


def _next_tag_span(
    html: str,
    open_re: re.Pattern[str],
    pos: int,
    closer_groups: dict[str, list[tuple[int, int, str]]],
    group_pos: dict[str, int],
) -> tuple[int, int, str, int] | None:
    """The next valid ``<tag ...>...(closer)`` span at or after ``pos``, or
    ``None`` if none remains -- same pairing rule as the old
    ``<(script|style)\\b[^>]*>.*?</\\1\\s*>``: the closer's tag name must be
    backreference-equivalent to its own opener's. The last two elements of
    the returned tuple are the closer's canonical group key and its index
    within that group's candidate list -- NOT yet marked used in
    ``group_pos`` (see below); pass them to :func:`_confirm_tag_span` once
    this exact span is the one actually consumed.

    Recomputed fresh from the caller's current ``pos`` rather than
    precomputed once for the whole document, because that ``pos`` moves for
    reasons this function does not see: `_strip_script_style` advances it
    past whichever tag type (script or style) it consumes next, and an
    opener of THIS type that starts before the new `pos` is no longer a
    valid candidate -- it sat inside the OTHER type's just-consumed span.
    Precomputing every span up front, independent of the other type,
    produced exactly that stale-span bug: with
    ``<style><script></style><script>hello</script>``, an independent
    script-only pass pairs the FIRST (nested, irrelevant) `<script` with the
    real, distant `</script>`, and once the style span is chosen that whole
    entry is discarded outright -- never re-examined from the style span's
    end, where a second, genuinely separate `<script>hello</script>` still
    needs to be found. Recomputing here (mirroring the old pattern's own
    single left-to-right ``.sub()`` scan, which finds each match strictly
    after the end of whatever the previous match consumed, of EITHER tag
    type) finds that second span correctly.

    Finding a candidate does NOT mark its closer used in ``group_pos`` --
    only excluding it for a reason that holds regardless of this specific
    opener's fate does. A found match is still tentative: the caller may
    yet discard it as stale (superseded by the other tag type), and a
    discarded opener's closer must remain available for whichever LATER
    opener finds it next -- in the example above, the first (nested,
    discarded) `<script` and the second (real) one must be able to claim
    the SAME closer in turn. Advancing ``group_pos`` past a closer that
    starts at or before this opener's own `>` IS safe to commit
    unconditionally: that closer cannot be ANY opener's match (a valid
    closer must start after its opener's own `>`), and every later opener
    starts even later still, so it stays excluded regardless of which
    opener is asking. A name-mismatched closer is skipped the same way --
    the canonical grouping means this does not currently occur in practice,
    kept as a safety net -- so it, too, is excluded unconditionally rather
    than only for this opener.

    A name-mismatched closer group does not mean no valid span exists later
    -- a different-spelled opener further right may still have its own
    closer -- so a failed opener falls through to the next one rather than
    giving up. ``closer_groups``/``group_pos`` are the caller's, built once
    per tag type and threaded through every call for that type; each
    group's pointer only moves forward, so the total work of permanently
    excluding a closer, summed across every call this function receives
    (not just within one), is bounded by the number of closers in that
    group -- not multiplied by how many times this is called or how many
    openers a single call tries. Trying several openers within one call,
    and being called again later from a larger ``pos``, both only ever scan
    forward: a later ``pos`` is always past every opener a previous call
    already tried (that call returned the first match at or after ITS
    ``pos``, and later calls only happen once the caller's ``pos`` has moved
    past that match's start), so no opener is ever rescanned.
    """
    while True:
        opener = open_re.search(html, pos)
        if not opener:
            return None
        gt = html.find(">", opener.end())
        if gt == -1:
            return None  # no '>' anywhere from here on; none after any later opener either
        opener_name = html[opener.start() + 1 : opener.end()]
        key = _canonical_tag_name(opener_name)
        candidates = closer_groups.get(key, ())
        idx = group_pos.get(key, 0)
        while idx < len(candidates) and candidates[idx][0] <= gt:
            idx += 1
        while idx < len(candidates) and not _tag_name_matches(opener_name, candidates[idx][2]):
            idx += 1  # safety net: canonical grouping should already guarantee this
        group_pos[key] = idx  # permanently-excluded closers only -- not the tentative match itself
        if idx < len(candidates):
            return (opener.start(), candidates[idx][1], key, idx)
        pos = opener.end()  # this opener's group is exhausted; try the next opener


def _confirm_tag_span(key: str, idx: int, group_pos: dict[str, int]) -> None:
    """Mark the closer at ``idx`` within ``key``'s group as actually
    consumed, once the span :func:`_next_tag_span` returned it in has been
    chosen rather than discarded as stale.
    """
    group_pos[key] = idx + 1


def _strip_script_style(html: str) -> str:
    """``html`` with every ``<script>...</script>``/``<style>...</style>``
    element removed (open tag through close tag, DOTALL body).

    The two tag types' NEXT candidate span is tracked independently (a
    `<script>` that is never closed does not stop a LATER, separately-closed
    `<style>` from being found -- the backreference in the old pattern made
    both tag names share one pattern, but not their fate), and whichever
    candidate starts first is consumed and reported. But unlike computing
    each type's WHOLE span list up front, the type that was NOT chosen has
    its candidate re-derived (via :func:`_next_tag_span`) from the new
    position once the chosen span is consumed, whenever that stale
    candidate started before it -- matching the old pattern's own single
    left-to-right ``.sub()`` scan, where every match (of either tag name) is
    found strictly after wherever the previous match, of EITHER name,
    ended. Reusing a stale candidate instead (as if the two types' spans
    could be computed independently and merged after the fact) is exactly
    the bug this function used to have: with
    ``<style><script></style><script>hello</script>``, a script-only pass
    pairs the FIRST (nested, irrelevant) `<script` with the far-away, real
    `</script>`, and simply discarding that candidate once the style span
    is chosen -- without looking again from the style span's end -- misses
    the second, genuinely separate `<script>hello</script>` entirely.
    """
    script_groups = _closer_groups(html, _SCRIPT_CLOSE_RE, len("script"))
    style_groups = _closer_groups(html, _STYLE_CLOSE_RE, len("style"))
    script_group_pos: dict[str, int] = {}
    style_group_pos: dict[str, int] = {}
    out = []
    pos = 0
    script_span = _next_tag_span(html, _SCRIPT_OPEN_RE, 0, script_groups, script_group_pos)
    style_span = _next_tag_span(html, _STYLE_OPEN_RE, 0, style_groups, style_group_pos)
    while script_span is not None or style_span is not None:
        if style_span is None or (script_span is not None and script_span[0] <= style_span[0]):
            chosen = script_span
            _confirm_tag_span(chosen[2], chosen[3], script_group_pos)
        else:
            chosen = style_span
            _confirm_tag_span(chosen[2], chosen[3], style_group_pos)
        out.append(html[pos : chosen[0]])
        pos = chosen[1]
        if script_span is not None and script_span[0] < pos:
            script_span = _next_tag_span(html, _SCRIPT_OPEN_RE, pos, script_groups, script_group_pos)
        if style_span is not None and style_span[0] < pos:
            style_span = _next_tag_span(html, _STYLE_OPEN_RE, pos, style_groups, style_group_pos)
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


_JS_ESCAPE_RE = re.compile(r"\\(u\{[0-9a-fA-F]{1,6}\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r\n|[\s\S])")
_SCRIPT_OPEN_TAG_REST_RE = re.compile(r"(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
_JS_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0", "\n": "", "\r\n": ""}
MAX_SCRIPT_TEXT_CHARS = 5_000_000


def _decode_js_escape(match: re.Match[str]) -> str:
    token = match.group(1)
    if token[0] == "u" and len(token) > 1:
        digits = token[2:-1] if token[1] == "{" else token[1:]
        try:
            return chr(int(digits, 16))
        except (ValueError, OverflowError):
            return ""
    if token[0] == "x" and len(token) == 3:
        return chr(int(token[1:], 16))
    return _JS_SIMPLE_ESCAPES.get(token, token)


def _join_surrogates(value: str) -> str:
    return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _script_bodies(html: str):
    pos = 0
    while True:
        opener = _SCRIPT_OPEN_RE.search(html, pos)
        if opener is None:
            return
        tag_rest = _SCRIPT_OPEN_TAG_REST_RE.match(html, opener.end())
        if tag_rest is None:
            return
        closer = _SCRIPT_CLOSE_RE.search(html, tag_rest.end())
        if closer is None:
            return
        yield html[tag_rest.end() : closer.start()]
        pos = closer.end()


def _literal_end(body: str, start: int, quote: str) -> int:
    cursor = start + 1
    close = -1
    while True:
        if close < cursor:
            close = body.find(quote, cursor)
            if close == -1:
                return -1
        escape = body.find("\\", cursor, close)
        if quote != "`" and body.find("\n", cursor, close if escape == -1 else escape) != -1:
            return -2
        if escape == -1:
            return close + 1
        cursor = escape + 2


def _literal_spans(body: str):
    upcoming = {quote: body.find(quote) for quote in "\"'`"}
    while True:
        found = [at for at in upcoming.values() if at != -1]
        if not found:
            return
        start = min(found)
        quote = body[start]
        end = _literal_end(body, start, quote)
        if end == -1:
            upcoming[quote] = -1
            resume = start + 1
        elif end == -2:
            line_end = body.find("\n", start)
            upcoming[quote] = body.find(quote, line_end)
            resume = start + 1
        else:
            yield start, end
            resume = end
        for other, at in upcoming.items():
            if at != -1 and at < resume:
                upcoming[other] = body.find(other, resume)


def script_literal_text(html: str) -> str:
    pieces: list[str] = []
    total = 0
    for body in _script_bodies(html or ""):
        for start, end in _literal_spans(body):
            decoded = _join_surrogates(_JS_ESCAPE_RE.sub(_decode_js_escape, body[start + 1 : end - 1]))
            text = _normalize(html_lib.unescape(_replace_tags_with_space(decoded)))
            if not text:
                continue
            pieces.append(text)
            total += len(text) + 1
            if total >= MAX_SCRIPT_TEXT_CHARS:
                return " ".join(pieces)
    return " ".join(pieces)


def anchorable_text_of_html(html: str) -> str:
    return _normalize(text_of_html(html) + " " + script_literal_text(html))


_VISIBLE_SKIPPED = frozenset({"script", "style", "noscript", "template", "title"})
_HEAD_TAGS = frozenset({"html", "head", "title", "meta", "link", "style", "script", "noscript", "base", "template"})


def _data_value(name: str, value: str | None) -> str:
    if not value or not name.startswith("data-"):
        return ""
    text = _normalize(_replace_tags_with_space(value))
    if text.lower().startswith(("data:", "javascript:")) or text.startswith(("{", "[")) or "://" in text:
        return ""
    return text


class _VisibleText(HTMLParser):
    def __init__(self, *, with_attributes: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str | tuple[str, ...]] = []
        self.depth = dict.fromkeys(_VISIBLE_SKIPPED, 0)
        self.in_head = False
        self.with_attributes = with_attributes
        self.attribute_chars = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "head":
            self.in_head = True
        elif self.in_head and tag not in _HEAD_TAGS:
            self.in_head = False
        if tag in self.depth:
            self.depth[tag] += 1
        if self.with_attributes and not self.in_head and not any(self.depth.values()):
            self._add_attributes(attrs)

    def _add_attributes(self, attrs: list) -> None:
        if self.attribute_chars >= MAX_SCRIPT_TEXT_CHARS:
            return
        values = tuple(text for text in (_data_value(name, value) for name, value in attrs) if text)
        if values:
            self.parts.append(values)
            self.attribute_chars += sum(len(text) for text in values)

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.in_head = False
        if tag in self.depth and self.depth[tag]:
            self.depth[tag] -= 1

    def handle_data(self, data: str) -> None:
        if any(self.depth.values()):
            return
        if self.in_head:
            if not data.strip():
                return
            self.in_head = False
        self.parts.append(data)


def visible_text_of_html(html: str) -> str:
    parser = _VisibleText()
    parser.feed(html)
    parser.close()
    return _normalize("".join(part for part in parser.parts if isinstance(part, str)))


_CACHED_HTML_CHARS = 2_000_000


@dataclass(frozen=True)
class _AnchorIndex:
    texts: tuple[str, ...]
    base: str
    slots: tuple[tuple[int, tuple[str, ...]], ...]
    slots_by_value: dict[str, tuple[int, ...]]


def _build_anchor_index(html: str) -> _AnchorIndex:
    parser = _VisibleText(with_attributes=True)
    parser.feed(html)
    parser.close()
    pieces: list[str] = []
    slots: list[tuple[int, tuple[str, ...]]] = []
    offset = 0
    for part in parser.parts:
        if isinstance(part, str):
            piece = _squash(part)
            pieces.append(piece)
            offset += len(piece)
            continue
        values = tuple(dict.fromkeys(value for value in (_squash(text) for text in part) if value))
        if values:
            slots.append((offset, values))
    visible = "".join(pieces)
    scripts = _squash(script_literal_text(html))
    slots_by_value: dict[str, list[int]] = {}
    for index, (_, values) in enumerate(slots):
        for value in values:
            slots_by_value.setdefault(value, []).append(index)
    return _AnchorIndex(
        texts=(visible, _squash(text_of_html(html)) + scripts),
        base=visible + scripts,
        slots=tuple(slots),
        slots_by_value={value: tuple(indexes) for value, indexes in slots_by_value.items()},
    )


_cached_anchor_index = functools.lru_cache(maxsize=8)(_build_anchor_index)


def _anchor_index(html: str) -> _AnchorIndex:
    html = html or ""
    if len(html) > _CACHED_HTML_CHARS:
        return _build_anchor_index(html)
    return _cached_anchor_index(html)


def _occurrence_mask(needle: str, value: str) -> int:
    mask = 0
    at = needle.find(value)
    while at != -1:
        mask |= 1 << at
        at = needle.find(value, at + 1)
    return mask


def _bits(mask: int):
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


class _QuoteMatcher:
    def __init__(self, index: _AnchorIndex, needle: str) -> None:
        self.index = index
        self.needle = needle
        self.starts: dict[str, int] = {}
        self.ends: dict[str, int] = {}
        self.after_char: dict[str, int] = {}

    def occurrences(self, value: str) -> int:
        mask = self.starts.get(value)
        if mask is None:
            mask = self.starts[value] = _occurrence_mask(self.needle, value)
        return mask

    def ending_in(self, value: str) -> int:
        mask = self.ends.get(value)
        if mask is None:
            needle, mask = self.needle, 0
            at = needle.find(value[0], max(1, len(needle) - len(value) + 1))
            while at != -1:
                if value.startswith(needle[at:]):
                    mask |= 1 << at
                at = needle.find(value[0], at + 1)
            self.ends[value] = mask
        return mask

    def preceded_by(self, char: str) -> int:
        mask = self.after_char.get(char)
        if mask is None:
            mask = 0
            for at, current in enumerate(self.needle[:-1]):
                if current == char:
                    mask |= 1 << (at + 1)
            self.after_char[char] = mask
        return mask

    def through_text(self, frontier: int, cursor: int, length: int) -> tuple[int, bool]:
        if not length:
            return frontier, False
        needle, base = self.needle, self.index.base
        reached = 0
        for at in _bits(frontier):
            if len(needle) - at <= length:
                if base.startswith(needle[at:], cursor):
                    return 0, True
            elif base.startswith(needle[at : at + length], cursor):
                reached |= 1 << (at + length)
        return reached, False

    def entering(self, offset: int, values: tuple[str, ...]) -> int:
        needle, base = self.needle, self.index.base
        seeds = 0
        for value in values:
            mask = self.occurrences(value)
            seeds |= mask & 1
            if offset and mask:
                for at in _bits(mask & self.preceded_by(base[offset - 1])):
                    if at <= offset and base.startswith(needle[:at], offset - at):
                        seeds |= 1 << at
        return seeds

    def matches(self, suffix_starts: dict[str, int], candidates: list[int]) -> bool:
        slots, base, done = self.index.slots, self.index.base, 1 << len(self.needle)
        frontier, cursor, position = 0, 0, 0
        slot = candidates[0]
        while True:
            if slot == len(slots):
                return self.through_text(frontier, cursor, len(base) - cursor)[1]
            offset, values = slots[slot]
            frontier, matched = self.through_text(frontier, cursor, offset - cursor)
            if matched:
                return True
            cursor = offset
            frontier |= self.entering(offset, values)
            consumed = 0
            for value in values:
                if frontier & self.ending_in(value):
                    return True
                consumed |= (frontier & self.occurrences(value)) << len(value)
                consumed |= suffix_starts.get(value, 0)
            frontier |= consumed
            if frontier & done:
                return True
            if frontier:
                slot += 1
                continue
            while position < len(candidates) and candidates[position] <= slot:
                position += 1
            if position == len(candidates):
                return False
            slot = candidates[position]


def _matches_with_attributes(index: _AnchorIndex, needle: str) -> bool:
    suffix_starts: dict[str, int] = {}
    candidates: set[int] = set()
    for value, slot_indexes in index.slots_by_value.items():
        if needle in value:
            return True
        starts = 0
        at = value.find(needle[0], max(1, len(value) - len(needle) + 1))
        while at != -1:
            if needle.startswith(value[at:]):
                starts |= 1 << (len(value) - at)
            at = value.find(needle[0], at + 1)
        if starts:
            suffix_starts[value] = starts
        if starts or value in needle:
            candidates.update(slot_indexes)
    if not candidates:
        return False
    return _QuoteMatcher(index, needle).matches(suffix_starts, sorted(candidates))


def quote_anchorable(selector: Selector, html: str) -> bool:
    needle = _squash(selector.exact)
    if not needle:
        return False
    index = _anchor_index(html)
    return any(needle in text for text in index.texts) or _matches_with_attributes(index, needle)


def resolve_anchors(selectors: dict[str, Selector], html: str) -> dict[str, str]:
    index = _anchor_index(html)
    states = dict.fromkeys(selectors, "missing")
    pending = dict(selectors)
    for text in index.texts:
        for key, selector in list(pending.items()):
            state = locate(selector, text, squashed=True)
            if state == "found":
                del pending[key]
            if state != "missing" and states[key] == "missing" or state == "found":
                states[key] = state
    for key, selector in pending.items():
        needle = _squash(selector.exact)
        if needle and _matches_with_attributes(index, needle):
            states[key] = "found"
    return states


_SQUASH_CHUNK_CHARS = 1 << 20


def _squash(value: str) -> str:
    value = value or ""
    if len(value) <= _SQUASH_CHUNK_CHARS:
        return "".join(value.split())
    return "".join(
        "".join(value[at : at + _SQUASH_CHUNK_CHARS].split()) for at in range(0, len(value), _SQUASH_CHUNK_CHARS)
    )


def anchor_present(selector: Selector, text: str) -> bool:
    needle = _squash(selector.exact)
    if not needle:
        return False
    return needle in _squash(text)


MAX_LOCATE_OCCURRENCES = 64


def _shared_suffix(left: str, right: str) -> int:
    count = 0
    for a, b in zip(reversed(left), reversed(right), strict=False):
        if a != b:
            break
        count += 1
    return count


def _shared_prefix(left: str, right: str) -> int:
    count = 0
    for a, b in zip(left, right, strict=False):
        if a != b:
            break
        count += 1
    return count


def locate(selector: Selector, text: str, *, squashed: bool = False) -> str:
    needle = _squash(selector.exact)
    if not needle:
        return "missing"
    haystack = text if squashed else _squash(text)
    first = haystack.find(needle)
    if first == -1:
        return "missing"
    starts = [first]
    at = haystack.find(needle, first + 1)
    while at != -1 and len(starts) <= MAX_LOCATE_OCCURRENCES:
        starts.append(at)
        at = haystack.find(needle, at + 1)
    if len(starts) == 1:
        return "found"
    if len(starts) > MAX_LOCATE_OCCURRENCES:
        return "ambiguous"
    before = _squash(selector.prefix)
    after = _squash(selector.suffix)
    scores = [
        _shared_suffix(before, haystack[max(0, start - len(before)) : start])
        + _shared_prefix(after, haystack[start + len(needle) : start + len(needle) + len(after)])
        for start in starts
    ]
    best = max(scores)
    return "found" if best > 0 and scores.count(best) == 1 else "ambiguous"
