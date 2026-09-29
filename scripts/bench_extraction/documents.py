"""Load a plain directory of converted documents, with an optional gold file.

The planted-corpus loader in `corpus.py` expects a generator's own layout.
This one takes what a real crawl leaves behind: a directory of converted
markdown. `doc_id` uses the SAME sha256-prefix rule so ids line up with an
existing crawl manifest and with the other loader.

The gold file, when given, is the same shape as the planted corpus's
`ground_truth.json`, so ONE scorer serves both corpora.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from scripts.bench_extraction.corpus import _SKIP, Document
from src.ingest.chunking import _sanitize_control_chars, chunk_text
from src.ingest.text_extract import UnsupportedDocument, extract_text

_MARKDOWN = {".md", ".markdown", ".txt"}


def load_document_corpus(
    docs_dir: Path,
    gold: Path | None = None,
    exclude: Iterable[Path] | None = None,
) -> tuple[list[Document], dict[str, Any] | None]:
    """Load every document under `docs_dir`.

    `exclude` names paths that are the bench's OWN files rather than corpus
    documents -- the gold file and the output directory. Both are routinely
    placed inside the corpus directory, and without this the loader ingests
    them as documents: the report's document count and model-call cost come
    out one (or more) too high, and a gold file with a text extension gets
    sent to the model as document content. The gold file is also rewritten
    by `gold bootstrap`, so the next run would ingest its own last output.
    """
    skip_paths = {p.resolve() for p in (exclude or ()) if p is not None}
    by_id: dict[str, Document] = {}
    for path in sorted(docs_dir.rglob("*")):
        resolved = path.resolve()
        if resolved in skip_paths or any(parent in skip_paths for parent in resolved.parents):
            continue
        # Same skip list as the planted-corpus loader (corpus.py): pointing
        # this loader at that same corpus -- which its own docstring invites,
        # and which is the only corpus anyone can smoke-test with locally --
        # must not silently ingest its ground_truth.json/sharing.yaml
        # bookkeeping as empty-text "documents" (finding 6).
        if not path.is_file() or path.name in _SKIP:
            continue
        content = path.read_bytes()
        doc_id = f"document:{hashlib.sha256(content).hexdigest()[:16]}"
        if doc_id in by_id:
            # Byte-identical file at a second path: ONE document. Returning
            # both would break every dict[doc_id, Document] lookup downstream.
            continue
        # Sanitize control characters the same way chunk_text does internally
        # (imported, not re-implemented), so doc.text matches what chunking
        # actually windows over and every chunk stays a real substring of it.
        text = _sanitize_control_chars(_document_text(path, content))
        by_id[doc_id] = Document(
            doc_id=doc_id,
            stable_id=str(path.relative_to(docs_dir)),
            name=path.name,
            path=str(path.relative_to(docs_dir)),
            text=text,
            chunk_texts=[c.text for c in chunk_text(text)],
        )

    truth = json.loads(gold.read_text(encoding="utf-8")) if gold else None
    return list(by_id.values()), truth


def _document_text(path: Path, content: bytes) -> str:
    """Markdown decodes directly; anything else goes through the PRODUCTION
    extractor, and yields empty text when it has no text layer. Never a
    raw-byte decode — that turns a scan into thousands of characters of
    binary noise and hands it to every model as a document."""
    if path.suffix.lower() in _MARKDOWN:
        return content.decode("utf-8", errors="strict")
    try:
        return extract_text(str(path)).full_text or ""
    except UnsupportedDocument:
        return ""
