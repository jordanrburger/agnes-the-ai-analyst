"""Block-level text comparison for the rendered side-by-side version preview.

The compare modal shows two versions of an artifact as live, rendered pages.
Readers could not tell what changed between them, so the embed route asks this
module which text blocks of one version do not appear (in order) in the other,
and a small reader-host script highlights those blocks in the rendered page.

Deliberately coarse and dependency-free: a "block" is the normalized text of a
block element (headings, paragraphs, list items, table cells, ...), compared
with :mod:`difflib`. Charts, images and data rendered at runtime from queries
are not compared -- the pill in the preview says so.

The normalization here MUST stay identical to ``normalize`` in
``app/web/static/artifacts/embed-diff.js``: the server computes the keys,
the browser matches them against the DOM text.
"""

from __future__ import annotations

import difflib
import re
from html.parser import HTMLParser
from typing import Any

__all__ = [
    "BLOCK_TAGS",
    "LEAF_TAGS",
    "block_texts",
    "changed_keys",
    "changed_words",
    "markdown_changes",
    "normalize",
    "removed_words",
]

#: Elements whose text makes up one comparable block.
BLOCK_TAGS = frozenset(
    {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "pre", "blockquote", "figcaption", "dt", "dd"}
)
#: Boxes compared as a block when no block or box sits inside them. MUST match ``LEAVES`` in embed-diff.js.
LEAF_TAGS = frozenset({"div", "section", "article", "aside", "header", "footer"})
#: Elements whose content is never text a reader sees.
_SKIP_TAGS = frozenset({"script", "style", "template"})
#: Upper bound on blocks per document -- keeps SequenceMatcher cheap.
MAX_BLOCKS = 500
#: Upper bound on one key's length -- keeps the injected island small.
MAX_KEY_CHARS = 200

MAX_WORD_BLOCK_CHARS = 2000
MIN_BLOCK_SIMILARITY = 0.5
_TOKEN = re.compile(r"\S+|\s+")

_ZERO_WIDTH = re.compile("[\u200b‌‍⁠﻿]")
_WHITESPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Remove zero-width chars, collapse whitespace, strip."""
    return _WHITESPACE.sub(" ", _ZERO_WIDTH.sub("", text)).strip()


class _BlockCollector(HTMLParser):
    """Collect the text of block elements.

    Nested blocks (a ``<p>`` inside an ``<li>``, a list inside a list item)
    each contribute their own text; the outer block keeps the text that sits
    directly in it plus everything nested -- the same thing ``textContent``
    gives the browser, which is what the client matches against.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._stack: list[list[str]] = []  # one text buffer per open block
        self._tags: list[str] = []  # tag name per open block
        self._nested: list[bool] = []  # per open block: a block or box opened inside it
        self._inner: list[list[str]] = []  # per open block: texts of the blocks finished inside it
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif (tag in BLOCK_TAGS or tag in LEAF_TAGS) and not self._skip_depth:
            self._nested = [True] * len(self._nested)
            self._stack.append([])
            self._tags.append(tag)
            self._nested.append(False)
            self._inner.append([])

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if (tag not in BLOCK_TAGS and tag not in LEAF_TAGS) or self._skip_depth or tag not in self._tags:
            return
        # Close every block opened after the matching start tag (implicitly
        # closed <p>/<li> in sloppy HTML), innermost first.
        while self._tags:
            open_tag = self._tags.pop()
            self._finish(open_tag, self._stack.pop(), self._nested.pop(), self._inner.pop())
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        for buf in self._stack:
            buf.append(data)

    def _finish(self, tag: str, buf: list[str], nested: bool, inner: list[str]) -> None:
        if tag in LEAF_TAGS and nested:
            return
        text = normalize("".join(buf))
        if not text:
            return
        if self._inner:
            self._inner[-1].append(text)
        if inner == [text]:
            return
        self.blocks.append(text)

    def close(self) -> None:
        super().close()
        while self._stack:
            self._finish(self._tags.pop(), self._stack.pop(), self._nested.pop(), self._inner.pop())


def block_texts(html: str) -> list[str]:
    """Return the normalized, non-empty texts of the block elements of ``html``."""
    parser = _BlockCollector()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 -- a highlight is best-effort, never a failure
        return parser.blocks[:MAX_BLOCKS]
    return parser.blocks[:MAX_BLOCKS]


def changed_keys(this_html: str, other_html: str) -> list[str]:
    """Blocks of THIS document that are inserted or replaced relative to OTHER.

    Keys are truncated to :data:`MAX_KEY_CHARS`; the client compares the same
    prefix. Duplicates are kept once, order preserved.
    """
    this_blocks = block_texts(this_html)
    other_blocks = block_texts(other_html)
    matcher = difflib.SequenceMatcher(a=other_blocks, b=this_blocks, autojunk=False)
    keys: list[str] = []
    seen: set[str] = set()
    for op, _a1, _a2, b1, b2 in matcher.get_opcodes():
        if op not in ("insert", "replace"):
            continue
        for block in this_blocks[b1:b2]:
            key = block[:MAX_KEY_CHARS]
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


MAX_WORD_DIFF_CHARS = 2000
MAX_REMOVED_CHARS = 2000
MAX_CHANGES_PER_BLOCK = 20
ANCHOR_WORDS = 6


CHANGE_ITEMS = 5
CHANGE_ITEM_CHARS = 80


def change_items(changes: list[dict[str, str]]) -> list[dict[str, str]]:
    from src.artifacts.version_notes import tidied

    items = []
    for c in changes[:CHANGE_ITEMS]:
        old, new = tidied(str(c.get("old") or ""), str(c.get("new") or ""))
        items.append(
            {
                "old": old[:CHANGE_ITEM_CHARS],
                "new": new[:CHANGE_ITEM_CHARS],
                "before": " ".join(str(c.get("before") or "").split()[-3:])[-CHANGE_ITEM_CHARS:],
            }
        )
    return items


def _whole(text: str) -> dict[str, str]:
    return {"old": text[:MAX_REMOVED_CHARS], "new": "", "before": ""}


def _changes_in_block(before: str, after: str, merged: bool = False) -> list[dict[str, str]]:
    if len(before) > MAX_WORD_DIFF_CHARS or len(after) > MAX_WORD_DIFF_CHARS:
        return [_whole(before)]
    old_words = before.split(" ")
    new_words = after.split(" ")
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    spans = [(a1, a2, b1, b2) for op, a1, a2, b1, b2 in matcher.get_opcodes() if op != "equal"]
    if merged and spans:
        spans = [(spans[0][0], spans[-1][1], spans[0][2], spans[-1][3])]
    return [
        {
            "old": " ".join(old_words[a1:a2])[:MAX_REMOVED_CHARS],
            "new": " ".join(new_words[b1:b2]),
            "before": " ".join(new_words[max(0, b1 - ANCHOR_WORDS) : b1]),
        }
        for a1, a2, b1, b2 in spans
    ]


MIN_PAIR_RATIO = 0.5


def _pair_blocks(old_blocks: list[str], new_blocks: list[str]) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    floor = 0
    for new_index, new_text in enumerate(new_blocks):
        best_ratio = MIN_PAIR_RATIO
        best_old = -1
        new_words = new_text.split(" ")
        for old_index in range(floor, len(old_blocks)):
            ratio = difflib.SequenceMatcher(a=old_blocks[old_index].split(" "), b=new_words, autojunk=False).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_old = old_index
        if best_old >= 0:
            pairs.append((best_old, new_index))
            floor = best_old + 1
    return pairs


def removed_words(this_html: str, other_html: str, merged: bool = False) -> dict[str, list[dict[str, str]]]:
    """Word changes from OTHER to THIS, keyed like :func:`changed_keys`.

    Each change is ``{old, new, before}``: the words OTHER had, the words THIS
    has in their place, and up to six words of THIS just before them, so the
    page can strike the old words through right beside the new ones. A
    replaced block pairs with its counterpart by position; old blocks with no
    counterpart, and blocks deleted outright, attach whole (``new`` and
    ``before`` empty) to the THIS block that now sits where they were (the
    last one when they were at the end).
    """
    this_blocks = block_texts(this_html)
    other_blocks = block_texts(other_html)
    if not this_blocks:
        return {}
    matcher = difflib.SequenceMatcher(a=other_blocks, b=this_blocks, autojunk=False)
    removed: dict[str, list[dict[str, str]]] = {}

    def attach(index: int, changes: list[dict[str, str]]) -> None:
        if changes:
            removed.setdefault(this_blocks[min(index, len(this_blocks) - 1)][:MAX_KEY_CHARS], []).extend(changes)

    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "delete":
            attach(b1, [_whole(" … ".join(other_blocks[a1:a2]))])
        elif op == "replace":
            if a2 - a1 == b2 - b1:
                pairs = [(offset, offset) for offset in range(a2 - a1)]
            else:
                pairs = _pair_blocks(other_blocks[a1:a2], this_blocks[b1:b2])
            for old_index, new_index in pairs:
                attach(
                    b1 + new_index,
                    _changes_in_block(other_blocks[a1 + old_index], this_blocks[b1 + new_index], merged),
                )
            matched = {old_index for old_index, _ in pairs}
            leftover = [other_blocks[a1 + i] for i in range(a2 - a1) if i not in matched]
            if leftover:
                attach(b2 - 1, [_whole(" … ".join(leftover))])
    return {key: changes[:MAX_CHANGES_PER_BLOCK] for key, changes in removed.items()}


_MARKDOWN_MARKERS = re.compile(
    r"(\*\*|__|~~|`|\*|(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])|^\s{0,3}(?:#{1,6}|>|[-*+]|\d+[.)])\s+)"
)
_MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")


def _plain_line(line: str) -> str:
    flat = _MARKDOWN_LINK.sub(r"\1", line)
    return normalize(_MARKDOWN_MARKERS.sub("", flat))


def markdown_changes(before: str, after: str, merged: bool = False) -> dict[str, Any]:
    old_lines = [line for line in (before or "").splitlines() if line.strip()]
    new_lines = [line for line in (after or "").splitlines() if line.strip()]
    text: list[dict[str, str]] = []
    formatting = 0
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "equal":
            continue
        old_block = old_lines[a1:a2]
        new_block = new_lines[b1:b2]
        if len(old_block) == len(new_block):
            pairs = [(i, i) for i in range(len(old_block))]
        else:
            pairs = _pair_blocks([_plain_line(x) for x in old_block], [_plain_line(x) for x in new_block])
        matched_old = {i for i, _ in pairs}
        matched_new = {j for _, j in pairs}
        for i, j in pairs:
            old_plain, new_plain = _plain_line(old_block[i]), _plain_line(new_block[j])
            if old_plain == new_plain:
                formatting += 1
            else:
                text.extend(_changes_in_block(old_plain, new_plain, merged))
        for i in range(len(old_block)):
            if i not in matched_old:
                text.append(_whole(_plain_line(old_block[i])))
        for j in range(len(new_block)):
            if j not in matched_new:
                text.append({"old": "", "new": _plain_line(new_block[j])[:MAX_REMOVED_CHARS], "before": ""})
    return {"text": text, "formatting": formatting}


def _word_ranges(this_text: str, other_text: str) -> list[list[int]]:
    if len(this_text) > MAX_WORD_BLOCK_CHARS or len(other_text) > MAX_WORD_BLOCK_CHARS:
        return []
    this_tokens = _TOKEN.findall(this_text)
    other_tokens = _TOKEN.findall(other_text)
    matcher = difflib.SequenceMatcher(a=other_tokens, b=this_tokens, autojunk=False)
    if matcher.ratio() < MIN_BLOCK_SIMILARITY:
        return []
    starts = [0]
    for token in this_tokens:
        starts.append(starts[-1] + len(token))
    ranges: list[list[int]] = []
    for op, _a1, _a2, b1, b2 in matcher.get_opcodes():
        if op not in ("insert", "replace"):
            continue
        for index in range(b1, b2):
            if this_tokens[index].isspace():
                continue
            start, end = starts[index], starts[index + 1]
            if ranges and ranges[-1][1] >= start - 1 and this_text[ranges[-1][1] : start].isspace():
                ranges[-1][1] = end
            else:
                ranges.append([start, end])
    return ranges


def changed_words(this_html: str, other_html: str) -> dict[str, list[list[int]]]:
    """Changed words inside blocks of THIS document that replace a similar block of OTHER.

    Maps a block's key (as in :func:`changed_keys`) to ``[start, end)`` character ranges in the block's full
    normalized text. A block with no similar counterpart is absent: the whole block is the change.
    """
    this_blocks = block_texts(this_html)
    other_blocks = block_texts(other_html)
    matcher = difflib.SequenceMatcher(a=other_blocks, b=this_blocks, autojunk=False)
    words: dict[str, list[list[int]]] = {}
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op != "replace":
            continue
        for offset in range(min(a2 - a1, b2 - b1)):
            block = this_blocks[b1 + offset]
            key = block[:MAX_KEY_CHARS]
            if key in words:
                continue
            ranges = _word_ranges(block, other_blocks[a1 + offset])
            if ranges:
                words[key] = ranges
    return words
