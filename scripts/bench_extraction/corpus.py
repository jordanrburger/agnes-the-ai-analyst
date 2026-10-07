"""Load the planted corpus off disk into the shape every arm consumes.

doc_id derivation is copied from the GENERATOR (scripts/eval/corpus_gen.py:
`sha256(content).hexdigest()[:16]`) rather than invented, because every
score in this bench is keyed on it matching ground_truth.json.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.ingest.chunking import _sanitize_control_chars, chunk_text
from src.ingest.text_extract import UnsupportedDocument, extract_text

_SKIP = {"ground_truth.json", "sharing.yaml"}
_MARKDOWN_EXTS = {"md", "markdown"}


@dataclass(frozen=True)
class Document:
    doc_id: str
    stable_id: str
    name: str
    path: str
    text: str
    chunk_texts: list[str]


def _extract_document_text(file_path: Path, content: bytes) -> str:
    """Text for one corpus file, using production rules rather than a raw decode.

    Markdown planted-corpus files are already prose text, so they are decoded
    directly. Everything else — the corpus's one planted PDF being the
    concrete case — goes through the same extractor production ingest uses,
    `src.ingest.text_extract.extract_text`, instead of blindly decoding
    arbitrary bytes as UTF-8. When that extractor raises `UnsupportedDocument`
    (no text layer, e.g. a scan with no OCR stage here; or the optional
    converter backend isn't installed), the document's text is the empty
    string. That is deliberate, not a shortcut: production models an OCR-less
    scan as yielding no markdown (OCR is a separate LLM stage this bench does
    not model), and the ground truth plants zero facts against this file, so
    an arm that extracts nothing from it is correct.
    """
    ext = file_path.suffix.lstrip(".").lower()
    if ext in _MARKDOWN_EXTS:
        return content.decode("utf-8")
    try:
        return extract_text(str(file_path)).full_text
    except UnsupportedDocument:
        return ""


def load_corpus(root: Path) -> tuple[list[Document], dict[str, Any]]:
    truth = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))
    by_sha: dict[str, dict[str, Any]] = {d["doc_id"]: d for d in truth["documents"]}

    docs: list[Document] = []
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file() or file_path.name in _SKIP:
            continue
        content = file_path.read_bytes()
        doc_id = f"document:{hashlib.sha256(content).hexdigest()[:16]}"
        meta = by_sha.get(doc_id, {})
        # Sanitize control characters the same way chunk_text does internally
        # (imported, not re-implemented), so every chunk is guaranteed to be
        # a substring of doc.text.
        text = _sanitize_control_chars(_extract_document_text(file_path, content))
        docs.append(
            Document(
                doc_id=doc_id,
                stable_id=meta.get("stable_id", ""),
                name=file_path.name,
                path=str(file_path.relative_to(root)),
                text=text,
                chunk_texts=[c.text for c in chunk_text(text)],
            )
        )
    return docs, truth
