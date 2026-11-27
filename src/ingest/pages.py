"""Page (and slide) numbers for extracted document text.

Search shows a passage with the page it came from, so each chunk carries the
page its text starts on (``corpus_chunks.page``). Nothing here adds text to a
document: page boundaries are either recorded as offsets while a reader joins
pages (the pypdf upload route), or read from markers the converter already
writes into the markdown it stores:

* PDF — :data:`src.ingest.convert.PAGE_BREAK` between every page, from both
  the structure pass and scan OCR. An unreadable or blank page still
  contributes its (empty) slot, so the n-th separator always opens page n+1.
  Read only from the converter's fresh output: a stored copy read back from
  disk may be a scan transcript from before rules inside a page were escaped.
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
_SLIDE_EXTS = frozenset({"pptx", "pptm", "ppsx", "ppsm", "potx", "potm", "ppt", "pps", "pot", "odp"})
_STORED_MARKDOWN_EXTS = ("md", "markdown")

_SLIDE_MARKER_RE = re.compile(r"<!--\s*Slide number:\s*(\d+)\s*-->")


def _line_ending_agnostic(literal: str) -> re.Pattern[str]:
    return re.compile("".join(r"\r?\n" if ch == "\n" else re.escape(ch) for ch in literal))


_PAGE_BREAK_RE = _line_ending_agnostic(PAGE_BREAK)
_LEADING_PAGE_BREAK_RE = _line_ending_agnostic(PAGE_BREAK.lstrip("\n"))


def source_kind(name: str | None, ext: str | None = None) -> str | None:
    """``"pdf"``, ``"slides"`` or ``None`` for a document's source type.

    ``ext`` is the extension the file is read as. A markdown file is typed by
    ``name`` only when ``name`` is its SOURCE name (``report.pdf``, from
    :func:`stored_source_name`): a markdown file's own name never proves it is
    a conversion, so ``report.pdf.md`` uploaded as markdown stays untyped.
    """
    read_as = (ext or "").lower().lstrip(".")
    if read_as in _STORED_MARKDOWN_EXTS:
        lowered = (name or "").lower()
        if lowered.endswith(tuple(f".{e}" for e in _STORED_MARKDOWN_EXTS)) or "." not in lowered:
            return None
        read_as = lowered.rsplit(".", 1)[-1]
    if read_as in _PDF_EXTS:
        return "pdf"
    if read_as in _SLIDE_EXTS:
        return "slides"
    return None


def stored_source_name(filename: str, path: str | None) -> str:
    """The source name of a stored conversion, or ``filename`` when it is not one.

    The SharePoint crawl stores ``Finance/report.pdf`` as ``report.md`` and
    keeps the source extension only in the file's ``path``: a markdown file
    whose path leaf names another format is that format's conversion.
    """
    leaf = (path or "").rsplit("/", 1)[-1]
    markdown = tuple(f".{e}" for e in _STORED_MARKDOWN_EXTS)
    if leaf and "." in leaf and filename.lower().endswith(markdown) and not leaf.lower().endswith(markdown):
        return leaf
    return filename


def pdf_page_starts(text: str) -> PageStarts:
    """Page starts of converter markdown whose pages are joined by ``PAGE_BREAK``."""
    if not text:
        return []
    page = 2 if _LEADING_PAGE_BREAK_RE.match(text) else 1
    starts: PageStarts = [(0, page)]
    for found in _PAGE_BREAK_RE.finditer(text):
        page += 1
        starts.append((found.start(), page))
    return starts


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
    return sum(1 for found in _PAGE_BREAK_RE.finditer(text) if found.start() <= end)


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
        first = len(chunk_text) - len(chunk_text.lstrip())
        return chunk_page + _breaks_through(chunk_text, offset) - _breaks_through(chunk_text, first)
    return chunk_page
