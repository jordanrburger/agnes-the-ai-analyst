"""Page (and slide) numbers on document chunks: extraction → chunking → corpus_chunks.page.

Fixtures are generated: a multi-page PDF written byte by byte (real text
content streams, read by both pypdf and pdfium) and a deck built with
python-pptx. Each line of text names its own page ("p3w…"), so a chunk's page
can be checked against the words it actually starts with.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.ingest.chunking import chunk_text
from src.ingest.convert import PAGE_BREAK, convert_to_markdown
from src.ingest.pages import (
    joined_page_starts,
    page_at,
    pdf_page_starts,
    slide_starts,
    source_kind,
)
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


# --------------------------------------------------------------- pages module


def test_source_kind_reads_the_inner_extension_of_a_stored_conversion():
    assert source_kind("Quarterly report.pdf.md", "md") == "pdf"
    assert source_kind("Board deck.PPTX.md", "md") == "slides"
    assert source_kind("legacy.ppt.markdown", "markdown") == "slides"
    assert source_kind("upload.pdf", "pdf") == "pdf"
    assert source_kind("x", "pptx") == "slides"
    assert source_kind("notes.md", "md") is None
    assert source_kind("contract.docx.md", "md") is None
    assert source_kind("budget.xlsx.md", "md") is None
    assert source_kind(None, None) is None


def test_pdf_page_starts_follow_the_converter_separator():
    text = PAGE_BREAK.join(["one", "two", "", "four"])
    starts = pdf_page_starts(text)
    assert [p for _, p in starts] == [1, 2, 3, 4]
    assert page_at(starts, text.index("one")) == 1
    assert page_at(starts, text.index("two")) == 2
    assert page_at(starts, text.index("four")) == 4
    # The separator belongs to the page it opens.
    assert page_at(starts, text.index("---")) == 2


def test_pdf_page_starts_when_leading_pages_are_blank_and_stripped():
    text = PAGE_BREAK.join(["", "", "three"]).strip()
    assert text.startswith("---")
    assert page_at(pdf_page_starts(text), text.index("three")) == 3


def test_slide_starts_and_text_before_the_first_slide():
    text = "intro\n<!-- Slide number: 1 -->\nA\n\n<!-- Slide number: 2 -->\nB"
    starts = slide_starts(text)
    assert starts == [(text.index("<!-- Slide number: 1"), 1), (text.index("<!-- Slide number: 2"), 2)]
    assert page_at(starts, 0) is None
    assert page_at(starts, text.index("B")) == 2


def test_joined_page_starts_keep_the_text_byte_for_byte():
    pages = ["  ", "first page", "", "third page  "]
    text, starts = joined_page_starts(pages, "\n\n")
    assert text == "\n\n".join(pages).strip()
    assert page_at(starts, text.index("first")) == 2
    assert page_at(starts, text.index("third")) == 4


# ----------------------------------------------------------- PDF extraction


def test_uploaded_pdf_via_pypdf_carries_page_starts_and_the_same_text(tmp_path, monkeypatch):
    import src.ingest.text_extract as te
    from pypdf import PdfReader

    monkeypatch.setattr(te, "_try_docling", lambda path: None)
    path = _write_pdf(tmp_path, "report.pdf", [_page_lines(1), _page_lines(2), [], _page_lines(4)])

    result = extract_text(str(path), "pdf")

    expected = "\n\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages).strip()
    assert result.full_text == expected
    assert [p for _, p in result.page_starts] == [1, 2, 3, 4]
    assert page_at(result.page_starts, result.full_text.index("p4w00")) == 4

    chunks = chunk_text(result)
    _assert_pdf_chunk_pages(chunks)
    assert {c.page for c in chunks} == {1, 2, 4}


def test_converted_pdf_stored_as_markdown_gets_pages_from_its_separators(tmp_path):
    pytest.importorskip("pypdfium2")
    path = _write_pdf(tmp_path, "report.pdf", [[], _page_lines(2), _page_lines(3), [], _page_lines(5)])

    markdown = convert_to_markdown(path, "application/pdf").markdown
    # What the SharePoint crawl stores and later re-reads: "<name>.md".
    result = extract_text_content(markdown, "md", "report.pdf.md")

    assert result.full_text == markdown
    chunks = chunk_text(result)
    _assert_pdf_chunk_pages(chunks)
    assert {c.page for c in chunks} == {2, 3, 5}

    stored = tmp_path / "0123abcd.md"
    stored.write_text(markdown, encoding="utf-8")
    from_disk = extract_text(str(stored), "md", name="report.pdf.md")
    assert from_disk.page_starts == result.page_starts


def test_markdown_that_is_not_a_converted_pdf_gets_no_pages():
    text = "intro\n\n---\n\nnext section"
    assert extract_text_content(text, "md", "notes.md").page_starts == []
    assert all(c.page is None for c in chunk_text(extract_text_content(text, "md", "notes.md")))


# -------------------------------------------------------------- slides


@pytest.fixture
def markitdown_route(monkeypatch):
    """Decks read by markitdown (the default image); Docling writes no slide markers."""
    pytest.importorskip("markitdown")
    import src.ingest.convert as convert

    monkeypatch.setattr(convert, "docling_capability", lambda: False)


def test_uploaded_deck_gets_slide_numbers(tmp_path, markitdown_route):
    path = _write_deck(tmp_path, "deck.pptx", 4)

    result = extract_text(str(path), "pptx")

    assert [p for _, p in result.page_starts] == [1, 2, 3, 4]
    chunks = chunk_text(result)
    assert {c.page for c in chunks} == {1, 2, 3, 4}
    for chunk in chunks:
        m = _SLIDE_TOKEN.search(chunk.text)
        assert m is not None
        assert chunk.page == int(m.group(1) or m.group(2)) or chunk.text.lstrip().startswith("<!--")


def test_stored_deck_conversion_gets_slide_numbers(tmp_path, markitdown_route):
    path = _write_deck(tmp_path, "deck.pptx", 3)
    markdown = convert_to_markdown(path, "").markdown

    result = extract_text_content(markdown, "md", "deck.pptx.md")

    assert [p for _, p in result.page_starts] == [1, 2, 3]
    assert {c.page for c in chunk_text(result)} == {1, 2, 3}


# ------------------------------------------------------------- chunking


def test_pages_never_change_chunk_text():
    pages = ["\n".join(_page_lines(n)) for n in range(1, 5)]
    markdown = PAGE_BREAK.join(pages)
    with_pages = chunk_text(extract_text_content(markdown, "md", "r.pdf.md"))
    without = chunk_text(ExtractResult(full_text=markdown))
    assert [c.text for c in with_pages] == [c.text for c in without]
    assert [c.ordinal for c in with_pages] == [c.ordinal for c in without]
    assert all(c.page is None for c in without)


def test_a_chunk_starting_inside_a_separator_takes_the_page_it_opens():
    markdown = PAGE_BREAK.join(["a" * 3000, "b" * 3000])
    chunks = chunk_text(extract_text_content(markdown, "md", "r.pdf.md"), target_chars=1000, overlap_chars=0)
    for chunk in chunks:
        first = chunk.text.lstrip()[0]
        if first == "a":
            assert chunk.page == 1
        else:
            assert chunk.page == 2, chunk.text[:20]


def test_page_offsets_survive_control_character_cleanup():
    pages = ["\x00" * 50 + "a" * 1500, "\x01" * 70 + "b" * 1500, "c" * 1500]
    markdown = PAGE_BREAK.join(pages)
    chunks = chunk_text(extract_text_content(markdown, "md", "r.pdf.md"), target_chars=400, overlap_chars=0)
    assert all("\x00" not in c.text and "\x01" not in c.text for c in chunks)
    expected = {"a": 1, "b": 2, "c": 3}
    for chunk in chunks:
        first = chunk.text.lstrip()[0]
        if first in expected:
            assert chunk.page == expected[first], chunk.text[:20]


# ------------------------------------------------------------- end to end


def test_ingested_pdf_stores_page_on_each_chunk(e2e_env, tmp_path, monkeypatch):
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
    assert rows
    assert {r["page"] for r in rows} == {1, 2, 3}
    for row in rows:
        token = _first_page_token(row["text"])
        assert token is not None
        assert row["page"] in (token, token - 1)


def test_ingested_stored_conversion_stores_page_and_plain_markdown_does_not(e2e_env, tmp_path):
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    corpus_id = file_corpora_repo().create(name="pages-md", slug="pages-md", description=None, created_by="u1")
    markdown = PAGE_BREAK.join("\n".join(_page_lines(n)) for n in (1, 2))
    ids = {}
    for name in ("policy.pdf.md", "policy notes.md"):
        stored = tmp_path / f"{len(ids)}.md"
        stored.write_text(markdown, encoding="utf-8")
        ids[name] = corpus_files_repo().add(
            corpus_id=corpus_id,
            filename=name,
            sha256=f"sha_{len(ids)}",
            file_type="md",
            size_bytes=stored.stat().st_size,
            storage_path=str(stored),
        )

    for file_id in ids.values():
        assert ingest_file(file_id) == "indexed"

    assert {r["page"] for r in corpus_chunks_repo().list_for_file(ids["policy.pdf.md"])} == {1, 2}
    assert {r["page"] for r in corpus_chunks_repo().list_for_file(ids["policy notes.md"])} == {None}


# ------------------------------------------------- SharePoint naming + stray rules


def test_stored_source_name_reads_the_source_type_from_the_path():
    from src.ingest.pages import stored_source_name

    assert stored_source_name("report.md", "Finance/Q3/report.pdf") == "report.pdf.md"
    assert stored_source_name("deck.md", "Sales/deck.pptx") == "deck.pptx.md"
    assert stored_source_name("notes.md", "Team/notes.md") == "notes.md"
    assert stored_source_name("notes.md", None) == "notes.md"
    assert stored_source_name("handbook.pdf", "handbook.pdf") == "handbook.pdf"
    # A path moved aside by a name clash loses its suffix: no pages, never wrong ones.
    assert source_kind(stored_source_name("report.md", "Finance/report.pdf~abc123"), "md") is None


@pytest.mark.parametrize("preloaded", [True, False], ids=["crawl", "reingest"])
def test_sharepoint_conversion_named_like_the_crawler_stores_pages(e2e_env, tmp_path, preloaded):
    from src.ingest.runner import ingest_file
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    slug = f"sp-pages-{preloaded}"
    corpus_id = file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u1")
    markdown = PAGE_BREAK.join("\n".join(_page_lines(n)) for n in (1, 2, 3))
    stored = tmp_path / "abcd.md"
    stored.write_text(markdown, encoding="utf-8")
    # What CollectionSink writes for a crawled "Finance/report.pdf".
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="report.md",
        sha256=f"sha_sp_{preloaded}",
        file_type="md",
        size_bytes=stored.stat().st_size,
        storage_path=str(stored),
        path="Finance/report.pdf",
    )

    status = ingest_file(file_id, preloaded_text=markdown) if preloaded else ingest_file(file_id)

    assert status == "indexed"
    rows = corpus_chunks_repo().list_for_file(file_id)
    assert {r["page"] for r in rows} == {1, 2, 3}
    _assert_pdf_chunk_pages([type("C", (), {"text": r["text"], "page": r["page"]}) for r in rows])


def test_a_rule_inside_a_page_does_not_add_a_page():
    from src.ingest.pdf_structure import neutralize_page_breaks

    pages = ["first\n\n---\n\nstill first", "---\n\nsecond", "third\n---"]
    markdown = PAGE_BREAK.join(neutralize_page_breaks(p) for p in pages)
    starts = pdf_page_starts(markdown)
    assert [p for _, p in starts] == [1, 2, 3]
    assert page_at(starts, markdown.index("still first")) == 1
    assert page_at(starts, markdown.index("second")) == 2
    assert page_at(starts, markdown.index("third")) == 3
    # A setext heading underline is not a lone rule and stays as written.
    assert neutralize_page_breaks("Title\n---") == "Title\n---"


# ------------------------------------------------------- page of a quoted passage


def test_passage_page_matches_the_document_page_for_every_passage():
    from src.ingest.pages import passage_page

    markdown = PAGE_BREAK.join("\n".join(_page_lines(n)) for n in range(1, 7))
    chunks = chunk_text(extract_text_content(markdown, "md", "r.pdf.md"))
    checked = 0
    for chunk in chunks:
        for m in _PAGE_TOKEN.finditer(chunk.text):
            if m.start() and chunk.text[m.start() - 1] not in "\n":
                continue  # only whole tokens at a line start
            assert passage_page(chunk.text, chunk.page, "pdf", m.start()) == int(m.group(1)), m.group(0)
            checked += 1
    assert checked > 200
    # Most chunks run onto a second page: the reason passages need their own page.
    assert sum(1 for c in chunks if PAGE_BREAK in c.text) >= len(chunks) // 2


def test_passage_page_on_slides_and_without_markers():
    from src.ingest.pages import passage_page

    text = "end of slide 3\n\n<!-- Slide number: 4 -->\nfour\n\n<!-- Slide number: 5 -->\nfive"
    assert passage_page(text, 3, "slides", 0) == 3
    assert passage_page(text, 3, "slides", text.index("four")) == 4
    assert passage_page(text, 3, "slides", text.index("five")) == 5
    assert passage_page("plain text", 7, "pdf", 3) == 7
    assert passage_page("plain text", None, "pdf", 3) is None
    assert passage_page("plain text", 2, None, 3) == 2
