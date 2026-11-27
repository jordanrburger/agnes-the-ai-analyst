"""Page (and slide) numbers for extracted document text.

Search shows a passage with the page it came from, so each chunk carries the
page its text starts on (``corpus_chunks.page``). Nothing here adds text to a
document: page boundaries are either recorded as offsets while a reader joins
pages (the pypdf upload route), or read from markers the converter already
writes into the markdown it stores:

* PDF — :data:`src.ingest.convert.PAGE_BREAK` between every page, from both
  the structure pass and scan OCR. An unreadable or blank page still
  contributes its (empty) slot, so the n-th separator always opens page n+1.
* PowerPoint — markitdown's ``<!-- Slide number: N -->`` before each slide.

Which of the two applies is decided by the document's source type, never by
sniffing the text: a ``---`` line in an ordinary markdown file is a rule, not
a page break. A converted SharePoint document is stored under its source name
plus ``.md`` (``report.pdf.md``), so the inner extension names the source.
Anything else (Word, spreadsheets, HTML, Docling output) gets no pages.

A page start is a ``(offset, page)`` pair: from ``offset`` in the text on, the
text belongs to ``page``. Offsets are ascending; a separator or slide marker
belongs to the page it opens.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Sequence

from src.ingest.convert import PAGE_BREAK

PageStarts = list[tuple[int, int]]

_PDF_EXTS = frozenset({"pdf"})
# Every presentation format the converter reads through markitdown's pptx
# reader (legacy and OpenDocument decks are resaved as .pptx first), so all of
# them carry the slide-number comments.
_SLIDE_EXTS = frozenset({"pptx", "pptm", "ppsx", "ppsm", "potx", "potm", "ppt", "pps", "pot", "odp"})
_STORED_MARKDOWN_EXTS = (".md", ".markdown")

_SLIDE_MARKER_RE = re.compile(r"<!--\s*Slide number:\s*(\d+)\s*-->")
# The converter strips the joined pages, so when page 1 is empty the first
# separator loses its leading blank line and the text opens with "---".
_LEADING_PAGE_BREAK = PAGE_BREAK.lstrip("\n")


def source_kind(name: str | None, ext: str | None = None) -> str | None:
    """``"pdf"``, ``"slides"`` or ``None`` for a document's source type.

    ``ext`` is the extension the file is read as; ``name`` its filename. A
    stored conversion (``deck.pptx.md``) is typed by its inner extension.
    """
    lowered = (name or "").lower()
    inner = ""
    for suffix in _STORED_MARKDOWN_EXTS:
        if lowered.endswith(suffix):
            stem = lowered[: -len(suffix)]
            inner = stem.rsplit(".", 1)[-1] if "." in stem else ""
            break
    candidate = inner or (ext or "").lower().lstrip(".")
    if candidate in _PDF_EXTS:
        return "pdf"
    if candidate in _SLIDE_EXTS:
        return "slides"
    return None


def stored_source_name(filename: str, path: str | None) -> str:
    """The name to type a stored conversion by.

    The SharePoint crawl stores ``Finance/report.pdf`` as ``report.md`` and
    keeps the source extension only in the file's ``path``, so a markdown
    file whose path names another format is typed as ``report.pdf.md``.
    """
    leaf = (path or "").rsplit("/", 1)[-1]
    if (
        leaf
        and filename.lower().endswith(_STORED_MARKDOWN_EXTS)
        and not leaf.lower().endswith(_STORED_MARKDOWN_EXTS)
        and "." in leaf
    ):
        return f"{leaf}.md"
    return filename


def pdf_page_starts(text: str) -> PageStarts:
    """Page starts of converter markdown whose pages are joined by ``PAGE_BREAK``."""
    if not text:
        return []
    starts: PageStarts = [(0, 1)]
    page = 1
    if text.startswith(_LEADING_PAGE_BREAK):
        page = 2
        starts = [(0, 2)]
    pos = 0
    while True:
        found = text.find(PAGE_BREAK, pos)
        if found == -1:
            return starts
        page += 1
        starts.append((found, page))
        pos = found + len(PAGE_BREAK)


def slide_starts(text: str) -> PageStarts:
    """Slide starts from markitdown's slide-number comments; ``[]`` when there are none."""
    return [(m.start(), int(m.group(1))) for m in _SLIDE_MARKER_RE.finditer(text)]


def marker_page_starts(text: str, kind: str | None) -> PageStarts:
    if kind == "pdf":
        return pdf_page_starts(text)
    if kind == "slides":
        return slide_starts(text)
    return []


def joined_page_starts(pages: Sequence[str], separator: str) -> tuple[str, PageStarts]:
    """Join page texts with ``separator`` and strip, recording where each page starts.

    Returns exactly ``separator.join(pages).strip()`` alongside the starts, so a
    reader keeps its text byte-for-byte and gains the offsets.
    """
    raw = separator.join(pages)
    text = raw.strip()
    lead = len(raw) - len(raw.lstrip())
    starts: PageStarts = []
    offset = 0
    for number, page in enumerate(pages, start=1):
        starts.append((min(max(0, offset - lead), len(text)), number))
        offset += len(page) + len(separator)
    return text, starts


def page_at(starts: PageStarts, offset: int) -> int | None:
    """The page that ``offset`` falls on, or ``None`` before the first start."""
    if not starts:
        return None
    index = bisect.bisect_right(starts, (offset, float("inf"))) - 1
    return starts[index][1] if index >= 0 else None


def _breaks_through(text: str, end: int) -> int:
    """Full ``PAGE_BREAK`` separators in ``text`` that start at or before ``end``."""
    count = 0
    pos = 0
    while True:
        found = text.find(PAGE_BREAK, pos)
        if found == -1 or found > end:
            return count
        count += 1
        pos = found + len(PAGE_BREAK)


def passage_page(chunk_text: str, chunk_page: int | None, kind: str | None, offset: int) -> int | None:
    """The page a passage at ``offset`` inside a stored chunk is on.

    ``corpus_chunks.page`` is where the chunk STARTS, and a chunk (~3,200
    characters) often runs onto the next page, or across several short
    slides. A result that quotes a passage from the middle of a chunk should
    cite the passage's own page. The chunk text still holds the converter's
    markers, so counting them gives it exactly. ``kind`` is
    :func:`source_kind` of the file. A chunk with no markers in its text (a
    pypdf upload) answers with its own page.
    """
    if chunk_page is None:
        return None
    offset = max(0, min(offset, len(chunk_text)))
    if kind == "slides":
        before = [m for m in _SLIDE_MARKER_RE.finditer(chunk_text) if m.start() <= offset]
        return int(before[-1].group(1)) if before else chunk_page
    if kind == "pdf":
        # chunk_page is the page of the chunk's first non-blank character, so
        # count only the separators between that character and the passage.
        first = len(chunk_text) - len(chunk_text.lstrip())
        return chunk_page + _breaks_through(chunk_text, offset) - _breaks_through(chunk_text, first)
    return chunk_page
