"""Comment-thread anchor selectors and the body-length limits enforced on
comment/reply text.

A comment thread is anchored to a *rendered text quote* of one specific
version of one publication, W3C-annotation style: ``exact`` plus a short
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
import re
from dataclasses import dataclass

__all__ = [
    "MAX_BODY_CHARS",
    "MAX_QUOTE_CHARS",
    "MAX_REPLIES_PER_THREAD",
    "MAX_THREAD_BYTES",
    "Selector",
    "anchor_present",
    "text_of_html",
    "validate_body",
]

#: Longest accepted comment/reply body, in characters.
MAX_BODY_CHARS = 10_000
#: Longest accepted quoted selection, in characters.
MAX_QUOTE_CHARS = 2_000
#: Aggregate budgets for one persisted thread -- both checked on the way in
#: (so no such record is ever written) and on the way out (so one that
#: somehow exists cannot be expensive to read).
MAX_REPLIES_PER_THREAD = 500
MAX_THREAD_BYTES = 2_000_000

_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>")
_TAG_RE = re.compile(r"<[^>]+>")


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


def validate_body(body: str, what: str) -> None:
    """Reject an empty or over-long comment/reply body."""
    if not (body or "").strip():
        raise ValueError(f"{what} body must not be empty")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"{what} body is too long ({len(body)} characters, maximum is {MAX_BODY_CHARS})")


def _normalize(value: str) -> str:
    """Collapse all whitespace runs to a single space, trimmed."""
    return " ".join((value or "").split())


def text_of_html(html: str) -> str:
    """Plain, whitespace-normalised text a reader would see in ``html``.

    ``<script>``/``<style>`` element *content* is dropped first (it is never
    prose a reader saw), every remaining tag is replaced by a space (so
    adjacent inline elements never fuse two words together), entities are
    unescaped, and the result is whitespace-collapsed -- the same rendering
    a comment selector was captured against client-side, so a quote anchored
    in the browser is re-findable here.
    """
    without_script_style = _SCRIPT_STYLE_RE.sub("", html or "")
    detagged = _TAG_RE.sub(" ", without_script_style)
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
