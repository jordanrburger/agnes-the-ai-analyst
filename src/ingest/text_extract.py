"""Text extraction for prose documents uploaded to a collection.

Office documents (``.docx``/``.pptx``) go through the shared converter in
:mod:`src.ingest.convert` — the same one the SharePoint crawl uses — which
prefers Docling (``agnes[docling]``, heavy, opt-in) and otherwise reads them
with markitdown from the ``[extraction]`` extra the default image ships. So a
format the crawl can read, an upload can read too, on the same image.

Everything else still takes this module's own readers: Docling first when it
is importable (never imported at module top — it pulls torch), otherwise a
lightweight per-format fallback with no extra dependencies (plain text, HTML,
``.eml``, ``.epub``, and PDF through pypdf). Folding the PDF route into the
shared converter's structure pass is the deliberately separate next step.
Formats no reader can take raise :class:`UnsupportedDocument` so the caller
can mark the file ``rejected`` rather than indexing garbage.
"""

from __future__ import annotations

import codecs
import html.parser
import logging
import posixpath
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from src.ingest.markdown_sections import heading_elements
from src.ingest.convert import (
    ConversionError,
    MissingConversionDependency,
    convert_to_markdown,
    docling_capability,
    docling_markdown,
)
from src.ingest.pages import PageStarts, joined_page_starts, marker_page_starts, slide_starts, source_kind

logger = logging.getLogger(__name__)

__all__ = ["ExtractResult", "UnsupportedDocument", "docling_capability", "extract_text", "extract_text_content"]

# Plain-text formats handled by a direct read (no dependency).
_PLAIN_EXTS = {"txt", "md", "markdown", "rtf", "text", "log"}
_MARKDOWN_EXTS = {"md", "markdown"}
_HTML_EXTS = {"html", "htm"}

# Formats the upload allowlist accepts (``src/corpus_allowlist.py``
# TIER1_EXTENSIONS) that this module hands to the shared converter
# (``src/ingest/convert.py``): Docling when installed, markitdown otherwise.
# Neither ships with the bare package — markitdown rides the ``[extraction]``
# extra (part of the default image), Docling the ``[docling]`` extra (the
# ``-rich`` image) — so on a build with NEITHER these are accepted at upload
# and then rejected by the background task, and the rejection has to say
# which of the two ends is missing: the file is fine, the image lacks a parser.
_OFFICE_EXTS = {"docx", "pptx"}

# Allowlisted, and readable by NO build. EMPTY on purpose: every tier-1
# extension now has a reader somewhere. It stays as the third option the drift
# guard in ``tests/test_ingest_optional_extras.py`` offers a future allowlist
# entry — add a fallback, name the missing extra, or record it here with the
# reason — so an entry with no reader fails a test instead of quietly becoming
# another accepted-then-rejected upload.
#
# It emptied out because the two formats it named went opposite ways: ``epub``
# got the stdlib reader below (a zip of XHTML, no dependency), and ``msg`` left
# the upload allowlist entirely (see ``src/corpus_allowlist.py``) rather than
# stay accepted with nothing able to read it. An extension named here MUST
# still be on the allowlist — the guard asserts that, because a name left
# behind after an allowlist removal describes a path no upload can reach.
_UNREADABLE_TIER1: set[str] = set()

# An EPUB is an untrusted zip, so extraction runs under ceilings rather than
# reading whatever the archive claims: a few KB of deflate can inflate to
# gigabytes, and the member count is unbounded.
_EPUB_MAX_TEXT_BYTES = 32 * 1024 * 1024
_EPUB_MAX_MEMBERS = 2000
# container.xml and the OPF are small by spec; capping them keeps a hostile
# archive from turning metadata parsing into the expensive part.
_EPUB_MAX_MANIFEST_BYTES = 1024 * 1024
_EPUB_DOC_SUFFIXES = (".xhtml", ".html", ".htm")

# The OPF/container pair is read with linear-time regexes rather than an XML
# parser on purpose. ``xml.etree.ElementTree`` is explicitly not safe against
# hostile input (entity expansion), all we need is three attributes, and
# ``defusedxml`` would be a new dependency for a format we just decided not to
# take one for.
#
# Two shapes these have to tolerate, both legal XML and both found by probing
# real-world variants rather than by reading the spec: attribute values in
# SINGLE quotes, and OPF elements carrying a namespace PREFIX (``<opf:item>``)
# instead of relying on the default namespace. Missing either does not fail
# loudly — it drops the spine and silently falls back to archive order, i.e.
# chapters in an arbitrary sequence.
#
# ``\b`` after the element name is load-bearing: without it ``item`` would also
# match ``itemref``. The attribute patterns anchor on a preceding space so
# ``id`` does not match inside ``data-id``.
_ELEM = r"<(?:[\w.-]+:)?%s\b"
_ATTR = r"""(?:^|\s)%s\s*=\s*(["'])([^"']*)\1"""
_ATTR_HEAD = r"""\s%s\s*=\s*(["'])"""
_RE_ROOTFILE_OPEN = re.compile(_ELEM % "rootfile", re.IGNORECASE)
_RE_ITEM_OPEN = re.compile(_ELEM % "item", re.IGNORECASE)
_RE_ITEMREF_OPEN = re.compile(_ELEM % "itemref", re.IGNORECASE)
_RE_FULL_PATH_HEAD = re.compile(_ATTR_HEAD % "full-path", re.IGNORECASE)
_RE_IDREF_HEAD = re.compile(_ATTR_HEAD % "idref", re.IGNORECASE)
_RE_ATTR_VALUE_END = re.compile(r"""([^"']*)(["'])""")
_RE_ATTR_ID = re.compile(_ATTR % "id", re.IGNORECASE)
_RE_ATTR_HREF = re.compile(_ATTR % "href", re.IGNORECASE)


def _last_attribute(text: str, head: re.Pattern[str], start: int, stop: int) -> re.Match[str] | None:
    last = None
    for opening in head.finditer(text, start, stop):
        value = _RE_ATTR_VALUE_END.match(text, opening.end())
        if value is not None and value.group(2) == opening.group(1):
            last = value
    return last


def _rootfile_path(text: str) -> str | None:
    pos = 0
    while True:
        opener = _RE_ROOTFILE_OPEN.search(text, pos)
        if opener is None:
            return None
        close = text.find(">", opener.end())
        found = _last_attribute(text, _RE_FULL_PATH_HEAD, opener.end(), len(text) if close == -1 else close)
        if found is not None:
            return found.group(1)
        if close == -1:
            return None
        pos = close


def _item_tags(text: str) -> Iterator[str]:
    pos = 0
    while True:
        opener = _RE_ITEM_OPEN.search(text, pos)
        if opener is None:
            return
        close = text.find(">", opener.end())
        if close == -1:
            return
        yield text[opener.start() : close + 1]
        pos = close + 1


def _itemref_ids(text: str) -> Iterator[str]:
    pos = 0
    while True:
        opener = _RE_ITEMREF_OPEN.search(text, pos)
        if opener is None:
            return
        close = text.find(">", opener.end())
        found = _last_attribute(text, _RE_IDREF_HEAD, opener.end(), len(text) if close == -1 else close)
        if found is not None:
            yield found.group(1)
            pos = found.end()
        elif close == -1:
            return
        else:
            pos = close


@dataclass
class ExtractResult:
    """Extracted document text.

    ``elements`` is an optional list of ``(section_path, text)`` pairs when the
    extractor recovers structure (e.g. Docling); ``full_text`` is always set.

    ``image_count`` carries :attr:`src.ingest.convert.ConvertResult.
    image_count` through for the office branch (the only one that can ever
    embed a picture markitdown drops) — ``0`` for every other reader in this
    module, which never see picture markup at all. The caller
    (``src/ingest/runner.py``) folds it into the indexed file's
    ``processing_detail`` so a reader — or an admin looking at the file —
    learns a document's own text was incomplete without re-scanning it for
    the in-band ``[image N of TOTAL …]`` disclosure.

    ``page_starts`` maps ``full_text`` offsets to page (or slide) numbers —
    see :mod:`src.ingest.pages`. Empty when the reader cannot tell pages
    apart; chunks then carry no page.
    """

    full_text: str
    elements: list[tuple[str | None, str]] = field(default_factory=list)
    image_count: int = 0
    notes: list[str] = field(default_factory=list)
    page_starts: PageStarts = field(default_factory=list)


def markdown_result(text: str, *, image_count: int = 0) -> ExtractResult:
    return ExtractResult(full_text=text, elements=heading_elements(text), image_count=image_count)


class UnsupportedDocument(Exception):
    """Raised when no available extractor can read the document."""


class ScannedPdf(UnsupportedDocument):
    pass


def _ext_of(path: str, file_type: str | None) -> str:
    if file_type and "/" not in file_type:
        return file_type.lower().lstrip(".")
    if "." in path:
        return path.rsplit(".", 1)[-1].lower()
    return ""


def _read_text_exactly(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class _HTMLTextExtractor(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self._parts.append(data)

    def text(self) -> str:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(self._parts)).strip()


def _strip_html(raw: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw)
    return parser.text()


def _try_docling(path: str) -> ExtractResult | None:
    """Docling for the formats this module still reads itself.

    Returns ``None`` when the extra is absent or Docling refuses the file, so
    the per-format fallback below takes over rather than crashing ingestion.
    Office formats never reach this: they go to the shared converter first,
    which runs the same engine (``src.ingest.convert.docling_markdown``).
    """
    md = docling_markdown(Path(path))
    if md is None or not md.strip():
        return None
    return markdown_result(md)


def _extract_office(path: str, ext: str) -> ExtractResult:
    """``.docx``/``.pptx`` through the shared converter.

    Two failure shapes, two different messages, because the operator's next
    move differs: no parser installed at all names BOTH extras that would
    read the file and where each ships; a parser that refused the document
    says the archive is the problem and that no image variant changes that.
    Uploading the file again — the obvious next move — helps in neither case,
    and the message must not invite it.
    """
    try:
        converted = convert_to_markdown(Path(path), "", suffix=f".{ext}")
    except MissingConversionDependency as exc:
        raise UnsupportedDocument(
            f"'.{ext}' needs an office-document parser and this deployment was built without one — "
            "the file was stored but cannot be indexed here. Either the 'extraction' extra "
            "(markitdown; part of the default image) or the 'docling' extra reads it: an operator "
            "can install agnes[extraction] on this instance or switch it to the '-rich' image "
            "(see docs/DEPLOYMENT.md → 'The -rich image variant')."
        ) from exc
    except ConversionError as exc:
        raise UnsupportedDocument(
            f"this '.{ext}' could not be read ({exc}). The file was stored; the archive itself is "
            "the problem, and no extra or image variant changes this. Saving it as a PDF and "
            "uploading that instead usually works."
        ) from exc
    result = markdown_result(converted.markdown, image_count=converted.image_count)
    if source_kind(None, ext) == "slides":
        result.page_starts = slide_starts(converted.markdown)
    return result


_RTF_SKIPPED_DESTINATIONS = frozenset(
    {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "pict",
        "header",
        "headerl",
        "headerr",
        "headerf",
        "footer",
        "footerl",
        "footerr",
        "footerf",
        "themedata",
        "colorschememapping",
        "latentstyles",
        "datastore",
        "listtable",
        "listoverridetable",
        "rsidtbl",
        "generator",
        "xmlnstbl",
        "fldinst",
        "object",
        "bkmkstart",
        "bkmkend",
    }
)
_RTF_NEWLINE_WORDS = frozenset({"par", "line", "sect", "page", "row"})
_RTF_SYMBOLS = {
    "tab": "\t",
    "emdash": "\u2014",
    "endash": "\u2013",
    "bullet": "\u2022",
    "lquote": "\u2018",
    "rquote": "\u2019",
    "ldblquote": "\u201c",
    "rdblquote": "\u201d",
}
_RTF_MAX_CONTROL_WORD = 32
_RTF_DEFAULT_CODEPAGE = "cp1252"
_RTF_CHARSET_WORDS = {"mac": "mac_roman", "pc": "cp437", "pca": "cp850"}


def _rtf_codepage(number: str) -> str | None:
    try:
        return codecs.lookup(f"cp{int(number)}").name
    except (LookupError, ValueError):
        return None


def _rtf_to_text(raw: str) -> str:
    if not raw.lstrip().startswith("{\\rtf"):
        return raw
    out: list[str] = []
    pending_bytes = bytearray()
    codepage = _RTF_DEFAULT_CODEPAGE
    pending_high: int | None = None
    uc_stack = [1]

    def flush_bytes() -> None:
        nonlocal pending_high
        if pending_bytes:
            out.append(pending_bytes.decode(codepage, errors="replace"))
            pending_bytes.clear()
            pending_high = None

    def emit(text: str) -> None:
        nonlocal pending_high
        flush_bytes()
        pending_high = None
        out.append(text)

    n = len(raw)
    i = 0
    depth = 0
    skip_depth = 0
    group_start = False
    unicode_skip = 0
    while i < n:
        ch = raw[i]
        if ch == "{":
            depth += 1
            group_start = True
            uc_stack.append(uc_stack[-1])
            i += 1
            continue
        if ch == "}":
            if skip_depth and depth <= skip_depth:
                skip_depth = 0
            depth = max(depth - 1, 0)
            if len(uc_stack) > 1:
                uc_stack.pop()
            group_start = False
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = raw[i]
            if nxt in "\\{}":
                if unicode_skip:
                    unicode_skip -= 1
                elif not skip_depth:
                    emit(nxt)
                i += 1
            elif nxt == "~":
                if not skip_depth:
                    emit(" ")
                i += 1
            elif nxt == "*":
                if group_start and not skip_depth:
                    skip_depth = depth
                i += 1
            elif nxt == "'":
                hex_digits = raw[i + 1 : i + 3]
                i += 3
                if unicode_skip:
                    unicode_skip -= 1
                elif not skip_depth:
                    try:
                        pending_bytes.append(int(hex_digits, 16))
                    except ValueError:
                        pass
            elif nxt.isalpha():
                start = i
                while i < n and i - start < _RTF_MAX_CONTROL_WORD and raw[i].isalpha() and raw[i].isascii():
                    i += 1
                word = raw[start:i]
                number_start = i
                if i < n and raw[i] == "-":
                    i += 1
                while i < n and i - number_start < 12 and raw[i].isdigit():
                    i += 1
                number = raw[number_start:i]
                if i < n and raw[i] == " ":
                    i += 1
                if group_start and word in _RTF_SKIPPED_DESTINATIONS and not skip_depth:
                    skip_depth = depth
                group_start = False
                if word == "ansicpg" and number:
                    codepage = _rtf_codepage(number) or codepage
                elif word in _RTF_CHARSET_WORDS:
                    codepage = _RTF_CHARSET_WORDS[word]
                elif word == "uc":
                    uc_stack[-1] = max(int(number), 0) if number.isdigit() else 1
                if skip_depth:
                    continue
                if word in _RTF_NEWLINE_WORDS:
                    emit("\n")
                elif word in _RTF_SYMBOLS:
                    emit(_RTF_SYMBOLS[word])
                elif word == "u" and number:
                    code = int(number)
                    code = code + 65536 if code < 0 else code
                    flush_bytes()
                    if 0xD800 <= code <= 0xDBFF:
                        pending_high = code
                    elif 0xDC00 <= code <= 0xDFFF:
                        if pending_high is not None:
                            out.append(chr(0x10000 + ((pending_high - 0xD800) << 10) + (code - 0xDC00)))
                        pending_high = None
                    elif 0 < code < 0x110000:
                        emit(chr(code))
                    unicode_skip = uc_stack[-1]
            else:
                i += 1
            group_start = False
            continue
        if ch in "\r\n":
            i += 1
            continue
        group_start = False
        i += 1
        if unicode_skip:
            unicode_skip -= 1
            continue
        if not skip_depth:
            emit(ch)
    flush_bytes()
    lines = "".join(out).split("\n")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.rstrip() for line in lines)).strip()


def _read_email(path: str) -> tuple[str, list[str]]:
    """Flatten an RFC-822 message (``.eml``) into indexable text.

    Stdlib only — no extra required. ``.eml`` is on the upload allowlist and
    had no reader at all, on any build: every one was accepted and then
    rejected. Email threads are ordinary corpus material, so a parser that
    ships with Python is the right answer rather than another extra.

    Headers worth searching (who/when/subject) are kept above the body; the
    text/plain part is preferred and HTML is stripped when that is all there
    is. Attachments are skipped: their bytes are not this file's text, and a
    file's own attachments arrive as their own uploads.
    """
    import email
    import email.policy

    with open(path, "rb") as fh:
        msg = email.message_from_binary_file(fh, policy=email.policy.default)

    lines = []
    for header in ("From", "To", "Cc", "Date", "Subject"):
        value = msg.get(header)
        if value:
            lines.append(f"{header}: {value}")

    body = ""
    if msg.is_multipart():
        plain = [p for p in msg.walk() if p.get_content_type() == "text/plain" and not p.get_filename()]
        html = [p for p in msg.walk() if p.get_content_type() == "text/html" and not p.get_filename()]
        chosen = plain or html
        parts = []
        for part in chosen:
            try:
                text = part.get_content()
            except Exception:
                continue
            parts.append(_strip_html(text) if part.get_content_type() == "text/html" else text)
        body = "\n\n".join(p for p in parts if p)
    else:
        try:
            raw = msg.get_content()
        except Exception:
            raw = ""
        body = _strip_html(raw) if msg.get_content_type() == "text/html" else raw

    if body:
        lines.append("")
        lines.append(body.strip())
    attachments = [name for name in (p.get_filename() for p in msg.walk()) if name]
    return "\n".join(lines).strip(), attachments


def _epub_member_bytes(zf: zipfile.ZipFile, name: str, budget: int) -> bytes:
    """Read at most ``budget`` bytes of one member. Never trusts the header's
    declared size — a zip bomb's whole trick is lying about it, so the ceiling
    is applied to the decompressed stream."""
    if budget <= 0:
        return b""
    try:
        with zf.open(name) as fh:
            return fh.read(budget)
    except Exception:
        return b""


def _epub_spine_order(zf: zipfile.ZipFile) -> list[str]:
    """Member names in spine (reading) order, or ``[]`` when unusable.

    File names inside an EPUB are arbitrary, so the spine is the only thing
    that states chapter order — and order is load-bearing downstream, where
    chunking hands a reader neighbouring text as context.
    """
    names = set(zf.namelist())
    if "META-INF/container.xml" not in names:
        return []
    container = _epub_member_bytes(zf, "META-INF/container.xml", _EPUB_MAX_MANIFEST_BYTES)
    rootfile_path = _rootfile_path(container.decode("utf-8", errors="replace"))
    if rootfile_path is None:
        return []
    opf_name = posixpath.normpath(unquote(rootfile_path).lstrip("/"))
    if opf_name not in names:
        return []
    opf = _epub_member_bytes(zf, opf_name, _EPUB_MAX_MANIFEST_BYTES).decode("utf-8", errors="replace")
    base = posixpath.dirname(opf_name)

    # Two passes per <item> rather than one regex over both attributes: they
    # appear in either order, and a single pattern spanning them would need a
    # backtracking-prone alternation.
    href_by_id = {}
    for chunk in _item_tags(opf):
        item_id = _RE_ATTR_ID.search(chunk)
        href = _RE_ATTR_HREF.search(chunk)
        if item_id and href:
            href_by_id[item_id.group(2)] = href.group(2)

    ordered: list[str] = []
    seen: set[str] = set()
    for idref in _itemref_ids(opf):
        href = href_by_id.get(idref)
        if not href:
            continue
        # An href is relative to the OPF's own directory and may be
        # percent-encoded; a fragment addresses a spot inside the document.
        target = posixpath.normpath(posixpath.join(base, unquote(href.split("#", 1)[0])))
        if target in names and target not in seen:
            seen.add(target)
            ordered.append(target)
    return ordered


def _try_epub(path: str) -> str | None:
    """Extract text from an EPUB with the stdlib. ``None`` when unreadable.

    An EPUB is a zip of XHTML documents, so this needs no dependency — the
    same call made for ``.eml``.
    """
    try:
        with zipfile.ZipFile(path) as zf:
            members = _epub_spine_order(zf)
            if not members:
                # EPUBs in the wild are malformed. Every XHTML member in
                # archive order is a worse reading order than the spine, but
                # it is real text — better than rejecting a file we can read.
                members = [n for n in zf.namelist() if n.lower().endswith(_EPUB_DOC_SUFFIXES)]

            parts: list[str] = []
            consumed = 0
            truncated = False
            for name in members[:_EPUB_MAX_MEMBERS]:
                remaining = _EPUB_MAX_TEXT_BYTES - consumed
                if remaining <= 0:
                    truncated = True
                    break
                raw = _epub_member_bytes(zf, name, remaining)
                consumed += len(raw)
                text = _strip_html(raw.decode("utf-8", errors="replace"))
                if text:
                    parts.append(text)
            if truncated or len(members) > _EPUB_MAX_MEMBERS:
                # Not silent: a truncated index answers questions about the
                # first half of a book and looks complete while doing it.
                logger.warning(
                    "epub text truncated: read %d of %d members, %d bytes (caps: %d members, %d bytes): %s",
                    min(len(members), _EPUB_MAX_MEMBERS),
                    len(members),
                    consumed,
                    _EPUB_MAX_MEMBERS,
                    _EPUB_MAX_TEXT_BYTES,
                    path,
                )
    except Exception:
        # Corrupt archive, unreadable central directory, etc.
        return None

    return "\n\n".join(parts).strip() or None


def _try_pdf(path: str) -> tuple[str, PageStarts] | None:
    """Extract PDF text and page starts with pypdf if importable; None when unavailable."""
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return None
    try:
        reader = PdfReader(path)
        return joined_page_starts([page.extract_text() or "" for page in reader.pages], "\n\n")
    except Exception as exc:
        raise UnsupportedDocument(
            f"this '.pdf' could not be parsed ({type(exc).__name__}). The file was stored; the PDF "
            "itself is damaged or encrypted, and no extra or image variant changes this."
        ) from exc


def extract_text_content(text: str, file_type: str | None, name: str = "", *, image_count: int = 0) -> ExtractResult:
    ext = _ext_of(name, file_type)
    if ext in _MARKDOWN_EXTS:
        result = markdown_result(text, image_count=image_count)
        result.page_starts = marker_page_starts(text, source_kind(name, ext))
        return result
    if ext in _PLAIN_EXTS or ext == "":
        starts = marker_page_starts(text, source_kind(name, ext))
        return ExtractResult(full_text=text, image_count=image_count, page_starts=starts)
    if ext in _HTML_EXTS:
        return ExtractResult(full_text=_strip_html(text), image_count=image_count)
    raise UnsupportedDocument(f"no in-memory text extractor for '.{ext}'")


def extract_text(path: str, file_type: str | None = None, *, name: str | None = None) -> ExtractResult:
    """Extract text from a prose document.

    Office formats go to the shared converter (Docling → markitdown). For the
    rest the order is Docling (if installed) → per-format lightweight
    fallback. Raises :class:`UnsupportedDocument` when nothing can read the
    file.

    ``name`` is the source name of a stored conversion whose ``path`` is a
    storage name; it only gives a stored deck conversion its slide numbers.
    """
    ext = _ext_of(path, file_type)

    if ext in _OFFICE_EXTS or ext == "vsdx":
        return _extract_office(path, ext)

    page_kind = source_kind(name, ext) if ext in _PLAIN_EXTS else None
    if page_kind is not None:
        text = _read_text_exactly(path)
        result = markdown_result(text) if ext in _MARKDOWN_EXTS else ExtractResult(full_text=text)
        result.page_starts = slide_starts(text) if page_kind == "slides" else []
        return result

    doc = _try_docling(path)
    if doc is not None and doc.full_text.strip():
        return doc

    if ext == "rtf":
        return ExtractResult(full_text=_rtf_to_text(_read_text(path)))
    if ext in _MARKDOWN_EXTS:
        return markdown_result(_read_text(path))
    if ext in _PLAIN_EXTS or ext == "":
        return ExtractResult(full_text=_read_text(path))
    if ext in _HTML_EXTS:
        return ExtractResult(full_text=_strip_html(_read_text(path)))
    if ext == "eml":
        text, attachments = _read_email(path)
        notes = []
        if attachments:
            shown = ", ".join(name[:80] for name in attachments[:10])
            more = f" and {len(attachments) - 10} more" if len(attachments) > 10 else ""
            notes.append(
                f"Skipped {len(attachments)} attachment(s): {shown}{more}. "
                "Upload them as their own files to index them."
            )
        return ExtractResult(full_text=text, notes=notes)
    if ext == "epub":
        text = _try_epub(path)
        if text:
            return ExtractResult(full_text=text)
        raise UnsupportedDocument(
            "this '.epub' could not be read — an EPUB is a zip of XHTML documents, and this "
            "archive is either corrupt or carries no text. The file was stored. No extra or "
            "image variant changes this; the archive itself is the problem."
        )
    if ext == "pdf":
        read = _try_pdf(path)
        if read is None:
            raise UnsupportedDocument("PDF text extraction needs the 'docling' extra or pypdf; neither is available")
        text, starts = read
        if not text.strip():
            raise ScannedPdf(
                "this PDF has no extractable text: it looks like a scan (page images only). The file was "
                "stored. Add a text layer with OCR (most scanners and PDF tools can) and upload it again."
            )
        return ExtractResult(full_text=text, page_starts=starts)

    raise UnsupportedDocument(f"no text extractor for '.{ext}'")
