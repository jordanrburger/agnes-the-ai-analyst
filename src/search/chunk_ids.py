from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any


def chunk_ids(chunks: Sequence[Mapping[str, Any]]) -> list[str]:
    """One id per chunk, from its file, section, text and which repeat of that text it is."""
    seen: Counter[tuple[str, str, str]] = Counter()
    ids = []
    for chunk in chunks:
        key = (chunk["file_id"], chunk.get("section_path") or "", chunk.get("text") or "")
        ids.append("ck_" + hashlib.sha256("\0".join((*key, str(seen[key]))).encode()).hexdigest()[:16])
        seen[key] += 1
    return ids
