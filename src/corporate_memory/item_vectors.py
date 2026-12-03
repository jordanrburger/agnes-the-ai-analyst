from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

logger = logging.getLogger(__name__)

QUESTION_KIND = "memory_open_question"
GAP_KIND = "memory_source_gap"
KINDS = (QUESTION_KIND, GAP_KIND)
EMBED_BATCH = 32
EMBED_SECONDS = 120.0
CLOSE_COSINE = {"bge-m3": 0.50}
MERGE_COSINE = {"bge-m3": 0.75}


@dataclass(frozen=True)
class VectorModel:
    fingerprint: str
    family: str
    builtin_key: str | None


def vector_model() -> VectorModel | None:
    from src.repositories import use_pg

    if not use_pg():
        return None
    from src.artifacts.search_models import builtin_key_of_fingerprint, embeddings_config

    config = embeddings_config()
    if config is None:
        return None
    family = next((name for name in CLOSE_COSINE if name in config.model.lower()), None)
    if family is None:
        return None
    return VectorModel(
        config.fingerprint, family, builtin_key_of_fingerprint(config.fingerprint) if config.builtin else None
    )


def _embed(model: VectorModel, texts: list[str]) -> list[list[float]] | None:
    from src.ingest.embeddings import embed_texts

    return embed_texts(texts, model.builtin_key)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def refresh(kind: str, texts: Mapping[str, str]) -> dict[str, int]:
    from src.repositories import search_index_repo

    repo = search_index_repo()
    known = repo.kind_hashes(kind)
    changed = [
        {"source_id": source_id, "content": text, "content_hash": digest}
        for source_id, text in texts.items()
        if text.strip() and known.get(source_id) != (digest := content_hash(text))
    ]
    gone = [source_id for source_id in known if not texts.get(source_id, "").strip()]
    if changed:
        repo.upsert_documents(kind, changed)
    if gone:
        repo.delete_documents(kind, gone)
    return {"written": len(changed), "removed": len(gone)}


def embed_missing(model: VectorModel, kinds: Sequence[str], *, deadline: float) -> int:
    from src.repositories import search_index_repo

    repo = search_index_repo()
    written = 0
    after = 0
    while time.monotonic() < deadline:
        rows = repo.documents_missing(model.fingerprint, EMBED_BATCH, after_id=after, kinds=kinds)
        if not rows:
            break
        vectors = _embed(model, [content for _, content, _ in rows])
        if vectors is None:
            break
        written += repo.set_vectors(
            model.fingerprint,
            [(doc_id, vector) for (doc_id, _, _), vector in zip(rows, vectors, strict=True)],
            expected_hashes={doc_id: digest for doc_id, _, digest in rows},
        )
        after = rows[-1][0]
    return written


def refresh_all(*, seconds: float = EMBED_SECONDS) -> dict[str, object]:
    from src.corporate_memory.open_questions import open_groups
    from src.corporate_memory.source_gap_routing import open_gap_texts
    from src.repositories import instance_mirror_repo

    model = vector_model()
    if model is None:
        return {"status": "skipped", "reason": "no embedding model with measured thresholds"}
    deadline = time.monotonic() + seconds
    groups = open_groups()
    own = instance_mirror_repo().own_threads([thread for g in groups for thread in g.threads])
    questions = refresh(QUESTION_KIND, {str(g.question_id): g.subject for g in groups if own & set(g.threads)})
    gaps = refresh(GAP_KIND, open_gap_texts(own_only=True))
    embedded = embed_missing(model, KINDS, deadline=deadline)
    return {"status": "ok", "questions": questions, "gaps": gaps, "embedded": embedded}


def _stored(model: VectorModel, kind: str, ids: Sequence[str]) -> tuple[list[str], np.ndarray]:
    from src.repositories import search_index_repo

    stored = search_index_repo().kind_vectors(model.fingerprint, kind, list(dict.fromkeys(ids)))
    order = sorted(stored)
    if not order:
        return [], np.zeros((0, 0), dtype=np.float32)
    matrix = np.asarray([stored[i] for i in order], dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return order, matrix / np.where(norms == 0, 1.0, norms)


def nearest(kind: str, text: str, ids: Sequence[str], *, limit: int) -> list[str]:
    model = vector_model()
    if model is None or not ids or not text.strip():
        return []
    order, matrix = _stored(model, kind, ids)
    if not order:
        return []
    embedded = _embed(model, [text])
    if not embedded:
        return []
    query = np.asarray(embedded[0], dtype=np.float32)
    query /= np.linalg.norm(query) or 1.0
    scores = matrix @ query
    floor = CLOSE_COSINE[model.family]
    ranked = sorted(
        ((float(s), i) for i, s in zip(order, scores, strict=True) if s >= floor), key=lambda p: (-p[0], p[1])
    )
    return [i for _, i in ranked[:limit]]


def neighbours(kind: str, ids: Sequence[str], *, limit: int | None = None) -> dict[str, list[str]]:
    model = vector_model()
    if model is None or len(ids) < 2:
        return {}
    order, matrix = _stored(model, kind, ids)
    if len(order) < 2:
        return {}
    scores = matrix @ matrix.T
    floor = MERGE_COSINE[model.family]
    found: dict[str, list[str]] = {}
    for row, item_id in enumerate(order):
        close = [
            (float(scores[row, col]), other)
            for col, other in enumerate(order)
            if col != row and scores[row, col] >= floor
        ]
        if close:
            found[item_id] = [other for _, other in sorted(close, key=lambda p: (-p[0], p[1]))[:limit]]
    return found
