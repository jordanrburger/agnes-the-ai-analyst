from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.ingest.chunking import Chunk, chunk_text
from src.ingest.embeddings import embed_texts
from src.ingest.text_extract import ExtractResult, UnsupportedDocument, extract_text, extract_text_content

logger = logging.getLogger(__name__)

EMBED_SLICE_SIZE = 32


@dataclass(frozen=True)
class SourceDocument:
    name: str
    file_type: str | None = None
    path: str | None = None
    text: str | None = None
    image_count: int = 0


@dataclass(frozen=True)
class IngestedDocument:
    chunks: list[Chunk]
    vectors: list[list[float]] | None
    image_count: int
    notes: list[str]


def extract_document(doc: SourceDocument) -> ExtractResult:
    if doc.text is not None:
        return extract_text_content(doc.text, doc.file_type, doc.name, image_count=doc.image_count)
    if doc.path is None:
        raise UnsupportedDocument("the document has neither text nor a file")
    return extract_text(doc.path, doc.file_type)


def embed_chunks(chunks: Sequence[Chunk], before_slice: Callable[[], object] | None = None) -> list[list[float]] | None:
    texts = [chunk.text for chunk in chunks]
    if not texts:
        return None
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_SLICE_SIZE):
        if before_slice is not None:
            before_slice()
        part = embed_texts(texts[start : start + EMBED_SLICE_SIZE])
        if part is None:
            return None
        vectors.extend(part)
    return vectors if len(vectors) == len(texts) else None


def ingest_document(doc: SourceDocument) -> IngestedDocument:
    extracted = extract_document(doc)
    chunks = chunk_text(extracted)
    try:
        vectors = embed_chunks(chunks)
    except Exception:
        logger.warning("embedding failed for document %s, continuing without vectors", doc.name, exc_info=True)
        vectors = None
    return IngestedDocument(chunks=chunks, vectors=vectors, image_count=extracted.image_count, notes=extracted.notes)
