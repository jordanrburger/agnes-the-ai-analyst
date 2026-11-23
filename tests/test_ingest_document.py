from __future__ import annotations

import pytest
from src.ingest.chunking import Chunk
from src.ingest.document import EMBED_SLICE_SIZE, SourceDocument, embed_chunks, extract_document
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
    ],
)
def test_text_input_is_extracted_without_a_file(name, file_type, text, kept, dropped):
    result = extract_document(SourceDocument(name=name, file_type=file_type, text=text))

    assert kept in result.full_text
    if dropped is not None:
        assert dropped not in result.full_text


def test_file_input_is_read_from_disk(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("from disk", encoding="utf-8")

    result = extract_document(SourceDocument(name="a.txt", file_type="txt", path=str(path)))

    assert result.full_text == "from disk"


def test_text_for_a_format_that_needs_its_own_reader_is_unsupported():
    with pytest.raises(UnsupportedDocument):
        extract_document(SourceDocument(name="a.docx", file_type="docx", text="converted elsewhere"))


def test_embedding_goes_in_slices_and_checks_the_hook_before_each(monkeypatch):
    calls: list[int] = []
    hooks: list[int] = []
    monkeypatch.setattr("src.ingest.document.embed_texts", _fake_embed(calls))
    chunks = [Chunk(ordinal=i, text=f"chunk {i}") for i in range(EMBED_SLICE_SIZE * 2 + 5)]

    vectors = embed_chunks(chunks, lambda: hooks.append(1))

    assert calls == [EMBED_SLICE_SIZE, EMBED_SLICE_SIZE, 5]
    assert len(hooks) == 3
    assert vectors is not None and len(vectors) == len(chunks)


def test_fewer_vectors_than_chunks_gives_no_vectors(monkeypatch):
    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: [[0.0]])

    assert embed_chunks([Chunk(ordinal=0, text="a"), Chunk(ordinal=1, text="b")]) is None


def test_a_later_slice_without_vectors_gives_no_vectors(monkeypatch):
    answers = iter([[[0.0]] * EMBED_SLICE_SIZE, None])
    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: next(answers))
    chunks = [Chunk(ordinal=i, text=f"c{i}") for i in range(EMBED_SLICE_SIZE + 1)]

    assert embed_chunks(chunks) is None
