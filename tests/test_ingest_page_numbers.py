"""Page (and slide) numbers on document chunks: extraction → chunking → corpus_chunks.page.

Fixtures are generated: a multi-page PDF written byte by byte (real text
content streams, read by both pypdf and pdfium) and a deck built with
python-pptx. Each line of text names its own page ("p3w…"), so a chunk's page
can be checked against the words it actually starts with.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from src.ingest.chunking import chunk_text
from src.ingest.convert import PAGE_BREAK, convert_to_markdown
from src.ingest.pages import (
    joined_page_starts,
    page_at,
    passage_page,
    pdf_page_starts,
    slide_starts,
    source_kind,
    stored_source_name,
)
from src.ingest.pdf_structure import neutralize_page_breaks
from src.ingest.text_extract import ExtractResult, extract_text, extract_text_content

LINES_PER_PAGE = 45


def _page_lines(page: int) -> list[str]:
    # ~80 chars a line, ~3,600 chars a page: a chunk (3,200 chars) is about a
    # page, so chunks land on page boundaries and inside pages both.
    return [
        f"p{page}w{line:02d} " + " ".join(f"word{page}x{line}x{k}" for k in range(6)) for line in range(LINES_PER_PAGE)
    ]


def _pdf_bytes(pages: list[list[str]]) -> bytes:
    """A valid PDF, one page per entry; an empty entry is a page with no text."""
    n = len(pages)
    font_id = 3 + 2 * n
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>\n",
        ("<< /Type /Pages /Kids [" + " ".join(f"{3 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>\n").encode(
            "ascii"
        ),
    ]
    for i, lines in enumerate(pages):
        ops = [b"BT /F1 9 Tf 40 760 Td 11 TL"]
        for line in lines:
            ops.append(f"({line}) Tj T*".encode("ascii"))
        ops.append(b"ET")
        stream = b"\n".join(ops) + b"\n" if lines else b""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>\n".encode("ascii")
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream\n")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\n")

    buf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf += f"{i} 0 obj\n".encode("ascii") + body + b"endobj\n"
    startxref = len(buf)
    buf += f"xref\n0 {len(objects) + 1}\n".encode("ascii") + b"0000000000 65535 f \n"
    for off in offsets:
        buf += f"{off:010d} 00000 n \n".encode("ascii")
    buf += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{startxref}\n%%EOF\n".encode("ascii")
    return bytes(buf)


def _write_pdf(tmp_path: Path, name: str, pages: list[list[str]]) -> Path:
    path = tmp_path / name
    path.write_bytes(_pdf_bytes(pages))
    return path


def _write_deck(tmp_path: Path, name: str, slides: int) -> Path:
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    layout = deck.slide_layouts[1]
    for number in range(1, slides + 1):
        slide = deck.slides.add_slide(layout)
        slide.shapes.title.text = f"Slide title s{number}"
        body = slide.placeholders[1].text_frame
        body.text = " ".join(f"s{number}t{k}" for k in range(500))
    path = tmp_path / name
    deck.save(str(path))
    return path


_PAGE_TOKEN = re.compile(r"\bp(\d+)w\d\d")
_SLIDE_TOKEN = re.compile(r"\bs(\d+)t\d+|title s(\d+)")


def _first_page_token(text: str) -> int | None:
    m = _PAGE_TOKEN.search(text)
    return int(m.group(1)) if m else None


def _assert_pdf_chunk_pages(chunks) -> None:
    assert chunks
    for chunk in chunks:
        token = _first_page_token(chunk.text)
        assert token is not None and chunk.page is not None, chunk.text[:80]
        if chunk.text.lstrip().startswith(f"p{token}w"):
            assert chunk.page == token, chunk.text[:80]
        else:
            # Started mid-line: on the first token's page, or the tail of the page before it.
            assert chunk.page in (token, token - 1), chunk.text[:80]


# Few, broad tests on purpose: CI budgets test CPU per test, and each of these
# checks one behaviour end to end on the same generated documents.


def test_page_starts_from_markers_offsets_and_names():
    # Source type comes from the name (and, for a SharePoint conversion, its path).
    assert source_kind("Quarterly report.pdf", "md") == "pdf"
    assert source_kind("Board deck.PPTX", "md") == "slides"
    assert source_kind("legacy.ppt", "markdown") == "slides"
    # A markdown file's own name never proves it is a conversion.
    assert source_kind("report.pdf.md", "md") is None
    assert source_kind("upload.pdf", "pdf") == "pdf"
    assert source_kind("x", "pptx") == "slides"
    for none in ("notes.md", "contract.docx.md", "budget.xlsx.md"):
        assert source_kind(none, "md") is None
    assert source_kind(None, None) is None
    assert stored_source_name("report.md", "Finance/Q3/report.pdf") == "report.pdf"
    assert stored_source_name("deck.md", "Sales/deck.pptx") == "deck.pptx"
    assert stored_source_name("report.pdf.md", "report.pdf.md") == "report.pdf.md"
    assert stored_source_name("notes.md", "Team/notes.md") == "notes.md"
    assert stored_source_name("notes.md", None) == "notes.md"
    assert stored_source_name("handbook.pdf", "handbook.pdf") == "handbook.pdf"
    # A path moved aside by a name clash loses its suffix: no pages, never wrong ones.
    assert source_kind(stored_source_name("report.md", "Finance/report.pdf~abc123"), "md") is None

    # PDF separators: the n-th opens page n+1, blank pages included; a separator
    # belongs to the page it opens.
    text = PAGE_BREAK.join(["one", "two", "", "four"])
    starts = pdf_page_starts(text)
    assert [p for _, p in starts] == [1, 2, 3, 4]
    assert [page_at(starts, text.index(w)) for w in ("one", "two", "four", "---")] == [1, 2, 4, 2]
    stripped = PAGE_BREAK.join(["", "", "three"]).strip()
    assert stripped.startswith("---")
    assert page_at(pdf_page_starts(stripped), stripped.index("three")) == 3

    # A rule inside one page is escaped so it does not count as a page.
    pages = ["first\n\n---\n\nstill first", "---\n\nsecond", "third\n---"]
    ruled = PAGE_BREAK.join(neutralize_page_breaks(p) for p in pages)
    ruled_starts = pdf_page_starts(ruled)
    assert [p for _, p in ruled_starts] == [1, 2, 3]
    assert [page_at(ruled_starts, ruled.index(w)) for w in ("still first", "second", "third")] == [1, 2, 3]
    assert neutralize_page_breaks("Title\n---") == "Title\n---"  # setext heading untouched

    # Slide markers; text before the first slide has no slide.
    deck = "intro\n<!-- Slide number: 1 -->\nA\n\n<!-- Slide number: 2 -->\nB"
    slides = slide_starts(deck)
    assert [p for _, p in slides] == [1, 2]
    assert page_at(slides, 0) is None
    assert page_at(slides, deck.index("B")) == 2

    # Offsets recorded while joining keep the text byte-for-byte.
    joined, joined_starts = joined_page_starts(["  ", "first page", "", "third page  "], "\n\n")
    assert joined == "\n\n".join(["  ", "first page", "", "third page  "]).strip()
    assert page_at(joined_starts, joined.index("first")) == 2
    assert page_at(joined_starts, joined.index("third")) == 4


def test_chunk_pages_never_change_chunk_text():
    pages = ["\n".join(_page_lines(n)) for n in range(1, 5)]
    markdown = PAGE_BREAK.join(pages)
    with_pages = chunk_text(extract_text_content(markdown, "md", "r.pdf"))
    without = chunk_text(ExtractResult(full_text=markdown))
    assert [(c.ordinal, c.text) for c in with_pages] == [(c.ordinal, c.text) for c in without]
    assert all(c.page is None for c in without)
    _assert_pdf_chunk_pages(with_pages)

    # A chunk starting inside a separator takes the page it opens.
    two = PAGE_BREAK.join(["a" * 3000, "b" * 3000])
    for chunk in chunk_text(extract_text_content(two, "md", "r.pdf"), target_chars=1000, overlap_chars=0):
        assert chunk.page == (1 if chunk.text.lstrip()[0] == "a" else 2), chunk.text[:20]

    # Offsets survive control-character cleanup.
    dirty = PAGE_BREAK.join(["\x00" * 50 + "a" * 1500, "\x01" * 70 + "b" * 1500, "c" * 1500])
    cleaned = chunk_text(extract_text_content(dirty, "md", "r.pdf"), target_chars=400, overlap_chars=0)
    assert all("\x00" not in c.text and "\x01" not in c.text for c in cleaned)
    expected = {"a": 1, "b": 2, "c": 3}
    for chunk in cleaned:
        first = chunk.text.lstrip()[0]
        if first in expected:
            assert chunk.page == expected[first], chunk.text[:20]

    # Markdown that is not a converted PDF: a rule is a rule, not a page.
    notes = extract_text_content("intro\n\n---\n\nnext section", "md", "notes.md")
    assert notes.page_starts == []
    assert all(c.page is None for c in chunk_text(notes))


def test_passage_page_matches_the_document_page_for_every_passage():
    markdown = PAGE_BREAK.join("\n".join(_page_lines(n)) for n in range(1, 7))
    chunks = chunk_text(extract_text_content(markdown, "md", "r.pdf"))
    checked = 0
    for chunk in chunks:
        for m in _PAGE_TOKEN.finditer(chunk.text):
            if m.start() and chunk.text[m.start() - 1] != "\n":
                continue  # only whole tokens at a line start
            assert passage_page(chunk.text, chunk.page, "pdf", m.start()) == int(m.group(1)), m.group(0)
            checked += 1
    assert checked > 200
    # Most chunks run onto a second page: the reason passages need their own page.
    assert sum(1 for c in chunks if PAGE_BREAK in c.text) >= len(chunks) // 2

    slides = "end of slide 3\n\n<!-- Slide number: 4 -->\nfour\n\n<!-- Slide number: 5 -->\nfive"
    assert [passage_page(slides, 3, "slides", slides.index(w)) for w in ("end", "four", "five")] == [3, 4, 5]
    assert passage_page("plain text", 7, "pdf", 3) == 7
    assert passage_page("plain text", None, "pdf", 3) is None
    assert passage_page("plain text", 2, None, 3) == 2


def test_pdf_pages_from_pypdf_upload_and_from_a_stored_conversion(tmp_path, monkeypatch):
    import src.ingest.text_extract as te
    from pypdf import PdfReader

    # Upload read by pypdf: same text as before, plus page offsets.
    monkeypatch.setattr(te, "_try_docling", lambda path: None)
    upload = _write_pdf(tmp_path, "report.pdf", [_page_lines(1), _page_lines(2), [], _page_lines(4)])
    result = extract_text(str(upload), "pdf")
    expected = "\n\n".join((p.extract_text() or "") for p in PdfReader(str(upload)).pages).strip()
    assert result.full_text == expected
    assert [p for _, p in result.page_starts] == [1, 2, 3, 4]
    chunks = chunk_text(result)
    _assert_pdf_chunk_pages(chunks)
    assert {c.page for c in chunks} == {1, 2, 4}

    # Converter markdown (structure pass), as the SharePoint crawl stores and re-reads it.
    pytest.importorskip("pypdfium2")
    source = _write_pdf(tmp_path, "source.pdf", [[], _page_lines(2), _page_lines(3), [], _page_lines(5)])
    markdown = convert_to_markdown(source, "application/pdf").markdown
    stored = extract_text_content(markdown, "md", "report.pdf")
    assert stored.full_text == markdown
    stored_chunks = chunk_text(stored)
    _assert_pdf_chunk_pages(stored_chunks)
    assert {c.page for c in stored_chunks} == {2, 3, 5}
    on_disk = tmp_path / "0123abcd.md"
    on_disk.write_text(markdown, encoding="utf-8")
    # Re-read from disk (a reingest): same pages, even where Docling is installed.
    monkeypatch.undo()
    reread = extract_text(str(on_disk), "md", name="report.pdf")
    assert reread.full_text == markdown and reread.page_starts == stored.page_starts
    crlf = tmp_path / "crlf.md"
    crlf.write_bytes(markdown.replace("\n", "\r\n", 1).encode("utf-8"))
    assert extract_text(str(crlf), "md", name="report.pdf").full_text == markdown.replace("\n", "\r\n", 1)
    assert extract_text_content(markdown, "md", "report.pdf.md").page_starts == []


def test_decks_get_slide_numbers_uploaded_and_stored(tmp_path, monkeypatch):
    if importlib.util.find_spec("markitdown") is None:
        pytest.skip("extraction extra not installed")
    import src.ingest.convert as convert

    # Decks read by markitdown (the default image); Docling writes no slide markers.
    monkeypatch.setattr(convert, "docling_capability", lambda: False)
    path = _write_deck(tmp_path, "deck.pptx", 4)

    uploaded = extract_text(str(path), "pptx")
    assert [p for _, p in uploaded.page_starts] == [1, 2, 3, 4]
    chunks = chunk_text(uploaded)
    assert {c.page for c in chunks} == {1, 2, 3, 4}
    for chunk in chunks:
        m = _SLIDE_TOKEN.search(chunk.text)
        assert m is not None
        assert chunk.page == int(m.group(1) or m.group(2)) or chunk.text.lstrip().startswith("<!--")

    stored = extract_text_content(uploaded.full_text, "md", "deck.pptx")
    assert stored.page_starts == uploaded.page_starts


def test_ingested_pdf_upload_stores_page_on_each_chunk(e2e_env, tmp_path, monkeypatch):
    import src.ingest.text_extract as te
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    monkeypatch.setattr(te, "_try_docling", lambda path: None)
    corpus_id = file_corpora_repo().create(name="pages", slug="pages", description=None, created_by="u1")
    path = _write_pdf(tmp_path, "stored-upload", [_page_lines(1), _page_lines(2), _page_lines(3)])
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="handbook.pdf",
        sha256="sha_handbook",
        file_type="pdf",
        size_bytes=path.stat().st_size,
        storage_path=str(path),
    )

    assert ingest_file(file_id) == "indexed"

    rows = corpus_chunks_repo().list_for_file(file_id)
    assert {r["page"] for r in rows} == {1, 2, 3}
    for row in rows:
        token = _first_page_token(row["text"])
        assert token is not None
        assert row["page"] in (token, token - 1)


def test_ingested_sharepoint_conversion_stores_pages_on_crawl_and_reingest(e2e_env, tmp_path):
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(name="sp-pages", slug="sp-pages", description=None, created_by="u1")
    markdown = PAGE_BREAK.join("\n".join(_page_lines(n)) for n in (1, 2, 3))

    def add(filename: str, path: str, n: int) -> str:
        stored = tmp_path / f"{n}.md"
        stored.write_text(markdown, encoding="utf-8")
        return corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=filename,
            sha256=f"sha_sp_{n}",
            file_type="md",
            size_bytes=stored.stat().st_size,
            storage_path=str(stored),
            path=path,
        )

    # What CollectionSink writes for a crawled "Finance/report.pdf": report.md.
    crawled = add("report.md", "Finance/report.pdf", 1)
    plain = add("policy notes.md", "Team/policy notes.md", 2)

    assert ingest_file(crawled, preloaded_text=markdown) == "indexed"  # the crawl
    crawl_rows = corpus_chunks_repo().list_for_file(crawled)
    assert {r["page"] for r in crawl_rows} == {1, 2, 3}
    _assert_pdf_chunk_pages([type("C", (), {"text": r["text"], "page": r["page"]}) for r in crawl_rows])

    assert ingest_file(crawled) == "indexed"  # a reingest reads the stored copy
    reingest_rows = corpus_chunks_repo().list_for_file(crawled)
    assert [(r["text"], r["page"]) for r in reingest_rows] == [(r["text"], r["page"]) for r in crawl_rows]
    assert not {r["id"] for r in reingest_rows} & {r["id"] for r in crawl_rows}

    assert ingest_file(plain) == "indexed"
    assert {r["page"] for r in corpus_chunks_repo().list_for_file(plain)} == {None}
