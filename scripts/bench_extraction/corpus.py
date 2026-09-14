"""Load the planted corpus off disk into the shape every arm consumes.

doc_id derivation is copied from the GENERATOR (scripts/eval/corpus_gen.py:
`sha256(content).hexdigest()[:16]`) rather than invented, because every
score in this bench is keyed on it matching ground_truth.json.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.ingest.chunking import chunk_text

# Control character pattern copied from src.ingest.chunking._CONTROL_CHARS_RE
# This must match what chunk_text uses internally so that chunks are substrings of doc.text
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_SKIP = {"ground_truth.json", "sharing.yaml"}


@dataclass(frozen=True)
class Document:
    doc_id: str
    stable_id: str
    name: str
    path: str
    text: str
    chunk_texts: list[str]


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
        text = content.decode("utf-8", errors="ignore")
        # Sanitize control characters the same way chunk_text does, so chunks
        # are guaranteed to be substrings of doc.text. The regex pattern must
        # match src.ingest.chunking._CONTROL_CHARS_RE exactly.
        sanitized_text = _CONTROL_CHARS_RE.sub("", text)
        docs.append(
            Document(
                doc_id=doc_id,
                stable_id=meta.get("stable_id", ""),
                name=file_path.name,
                path=str(file_path.relative_to(root)),
                text=sanitized_text,
                chunk_texts=[c.text for c in chunk_text(sanitized_text)],
            )
        )
    return docs, truth
