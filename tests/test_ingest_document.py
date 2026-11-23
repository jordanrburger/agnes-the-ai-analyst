from __future__ import annotations

import pytest
from src.ingest.document import SourceDocument, embed_chunks, extract_document, ingest_document

from src.ingest import document
from src.ingest.chunking import Chunk
from src.ingest.text_extract import UnsupportedDocument


def _fake_embed(calls: list[int]):
    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        return [[float(len(t))] for t in texts]

    return embed


@pytest.mark.parametrize(
    ("name", "file_type", "text", "kept", "dropped"),
    [
        ("notes.md", "md", "# Title\n\nbody", "# Title", None),
        ("page.html", "html", "<html><body><h1>Title</h1><p>body</p></body></html>", "Title", "<h1>"),
        ("unknown", None, "plain", "plain", None),
    ],
)
def test_text_input_is_extracted_without_a_file(name, file_type, text, kept, dropped):
    result = extract_document(SourceDocument(name=name, file_type=file_type, text=text))

    assert kept in result.full_text
    if dropped is not None:
        assert dropped not in result.full_text


def test_text_input_carries_the_callers_image_count():
    result = extract_document(SourceDocument(name="a.md", file_type="md", text="body", image_count=3))

    assert result.image_count == 3


def test_file_input_is_read_from_disk(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("from disk", encoding="utf-8")

    result = extract_document(SourceDocument(name="a.txt", file_type="txt", path=str(path)))

    assert result.full_text == "from disk"


@pytest.mark.parametrize(
    "doc",
    [
        SourceDocument(name="a.md"),
        SourceDocument(name="a.docx", file_type="docx", text="converted elsewhere"),
    ],
)
def test_input_with_no_usable_content_is_unsupported(doc):
    with pytest.raises(UnsupportedDocument):
        extract_document(doc)


def test_embedding_goes_in_slices_and_checks_the_hook_before_each(monkeypatch):
    calls: list[int] = []
    hooks: list[int] = []
    monkeypatch.setattr(document, "embed_texts", _fake_embed(calls))
    chunks = [Chunk(ordinal=i, text=f"chunk {i}") for i in range(document.EMBED_SLICE_SIZE * 2 + 5)]

    vectors = embed_chunks(chunks, lambda: hooks.append(1))

    assert calls == [document.EMBED_SLICE_SIZE, document.EMBED_SLICE_SIZE, 5]
    assert len(hooks) == 3
    assert vectors is not None and len(vectors) == len(chunks)


def test_a_hook_that_raises_stops_embedding(monkeypatch):
    monkeypatch.setattr(document, "embed_texts", _fake_embed([]))

    def stop() -> None:
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        embed_chunks([Chunk(ordinal=0, text="x")], stop)


def test_no_embedding_model_means_no_vectors(monkeypatch):
    monkeypatch.setattr(document, "embed_texts", lambda texts: None)

    result = ingest_document(SourceDocument(name="a.md", file_type="md", text="body"))

    assert [c.text for c in result.chunks] == ["body"]
    assert result.vectors is None


def test_an_embedding_crash_degrades_to_no_vectors(monkeypatch):
    def boom(texts):
        raise RuntimeError("model crashed")

    monkeypatch.setattr(document, "embed_texts", boom)

    result = ingest_document(SourceDocument(name="a.md", file_type="md", text="body"))

    assert len(result.chunks) == 1
    assert result.vectors is None


def test_ingest_document_returns_chunks_with_one_vector_each(monkeypatch):
    monkeypatch.setattr(document, "embed_texts", _fake_embed([]))

    result = ingest_document(SourceDocument(name="a.md", file_type="md", text="x" * 7000, image_count=2))

    assert len(result.chunks) > 1
    assert result.vectors is not None and len(result.vectors) == len(result.chunks)
    assert result.image_count == 2
