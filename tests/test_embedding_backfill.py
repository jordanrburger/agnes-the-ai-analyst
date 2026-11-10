from __future__ import annotations

from src.ingest import embedding_backfill


class _Chunks:
    def __init__(self, missing: set[str]) -> None:
        self.missing = set(missing)

    def list_missing_embeddings(self, *, after_id: str | None, limit: int) -> list[dict]:
        ids = sorted(i for i in self.missing if i > (after_id or ""))[:limit]
        return [{"id": i, "text": f"chunk {i}"} for i in ids]

    def set_missing_embeddings(self, vectors: dict[str, list[float]]) -> int:
        self.missing -= set(vectors)
        return len(vectors)


class _Jobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict, int]] = []

    def enqueue(self, kind: str, payload: dict, *, priority: int, idempotency_key: str) -> dict:
        self.enqueued.append((kind, payload, priority))
        return {"id": "job", "deduped": False}


def test_a_pass_that_started_mid_table_wraps_to_the_start(monkeypatch):
    chunks = _Chunks({"a", "b", "d", "e"})
    jobs = _Jobs()
    monkeypatch.setattr(embedding_backfill, "embedding_extra_installed", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embed_texts", lambda texts: [[0.0] * 384 for _ in texts])
    monkeypatch.setattr(embedding_backfill, "corpus_chunks_repo", lambda: chunks)
    monkeypatch.setattr(embedding_backfill, "jobs_repo", lambda: jobs)

    tail = embedding_backfill.backfill_missing_embeddings(after_id="c")
    assert (tail["embedded"], tail["remaining"], tail["after_id"]) == (2, True, None)
    assert embedding_backfill.continue_backfill(tail) is True
    assert jobs.enqueued == [("corpus-chunks-embed", {}, -1)]

    head = embedding_backfill.backfill_missing_embeddings(**jobs.enqueued[0][1])
    assert (head["embedded"], head["remaining"], chunks.missing) == (2, False, set())
    assert embedding_backfill.continue_backfill(head) is False
