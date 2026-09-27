"""Does a document carry its author's own slides?

The server-side twin of rule 1 in ``app/web/static/artifacts/slide-model.js``
(explicit marks): an element with a ``data-slide`` attribute or a ``slide``
class, at any depth, none nested in another, at least two of them. Only that
rule is mirrored here — it is the one that tells "the author built a deck"
apart from "Agnes will cut this document into slides at its headings or
``<hr>`` runs" (rules 2-4), which is all the publish default and the detail
page need to know. Nested marks make the rule inapplicable, exactly as in the
reader, so a carousel reusing ``.slide`` inside real content is not a deck.
"""

from __future__ import annotations

from html.parser import HTMLParser

# Elements a browser never renders as content; slide-model.js skips them too.
_SKIP_TAGS = frozenset({"script", "style", "template", "noscript"})
# Void elements never get an end tag, so they must not be pushed on the stack.
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


class _SlideMarkCounter(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # One bool per open element: is it an explicit slide mark?
        self._stack: list[tuple[str, bool]] = []
        self._skip_depth = 0
        self.marks = 0
        self.nested = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth:
            if tag in _SKIP_TAGS:
                self._skip_depth += 1
            return
        if tag in _SKIP_TAGS:
            self._skip_depth = 1
            return
        classes = next((v or "" for k, v in attrs if k == "class"), "").split()
        is_mark = any(k == "data-slide" for k, _ in attrs) or "slide" in classes
        if is_mark:
            if any(open_mark for _, open_mark in self._stack):
                self.nested = True
            self.marks += 1
        if tag not in _VOID_TAGS:
            self._stack.append((tag, is_mark))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # `<div class="slide"/>` is not self-closing in HTML, but a mark with
        # no content still counts; it just never encloses anything.
        if self._skip_depth or tag in _SKIP_TAGS:
            return
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS and self._stack and self._stack[-1][0] == tag:
            self._stack.pop()

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            if tag in _SKIP_TAGS:
                self._skip_depth -= 1
            return
        # Pop to the matching open tag; an unmatched end tag is ignored, the
        # lenient recovery a browser applies to sloppy author markup.
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                return


def author_slide_count(html: str) -> int | None:
    """Number of slides the author marked, or ``None`` when it is not a deck.

    ``None`` means the reader's presentation mode falls through to its own
    split (``<hr>`` runs, headings, or one scrollable slide).
    """
    parser = _SlideMarkCounter()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 — a markup oddity means "no deck", never an error
        return None
    if parser.nested or parser.marks < 2:
        return None
    return parser.marks
