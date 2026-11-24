from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.ingest import embedding_backfill


def _seed_unembedded_chunks(count: int) -> list[str]:
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    cid = file_corpora_repo().create(name="backfill", slug="backfill", description=None, created_by="u")
    fid = corpus_files_repo().add(
        corpus_id=cid,
        filename="backfill.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path="/x",
    )
    corpus_chunks_repo().add_many(
        [{"corpus_id": cid, "file_id": fid, "ordinal": i, "text": f"chunk {i}"} for i in range(count)]
    )
    return [row["id"] for row in corpus_chunks_repo().list_missing_embeddings(after_id=None, limit=count)]


def test_a_pass_that_started_mid_table_wraps_to_the_start(e2e_env, monkeypatch):
    from src.repositories import corpus_chunks_repo, jobs_repo

    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])
    ids = _seed_unembedded_chunks(4)

    tail = embedding_backfill.backfill_missing_embeddings(after_id=ids[1])
    assert (tail["embedded"], tail["remaining"], tail["after_id"]) == (2, True, None)
    assert embedding_backfill.continue_backfill(tail) is True
    (job,) = jobs_repo().list(kind="corpus-chunks-embed", limit=10)
    assert (job["payload_json"], job["priority"]) == ({}, -1)

    head = embedding_backfill.backfill_missing_embeddings(after_id=job["payload_json"].get("after_id"))
    assert (head["embedded"], head["remaining"]) == (2, False)
    assert corpus_chunks_repo().list_missing_embeddings(after_id=None, limit=10) == []
    assert embedding_backfill.continue_backfill(head) is False


def test_the_backfill_skips_when_nothing_can_embed(monkeypatch):
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: False)

    result = embedding_backfill.backfill_missing_embeddings()

    assert (result["status"], result["embedded"]) == ("skipped", 0)
    assert "no embedding endpoint" in result["reason"]


@pytest.mark.parametrize(("on_cpu", "batch", "rests"), [(True, 8, True), (False, 64, False)])
def test_cpu_embedding_runs_in_small_batches_and_rests_before_the_next_run(e2e_env, monkeypatch, on_cpu, batch, rests):
    from src.repositories import jobs_repo

    sizes: list[int] = []

    def _embed(texts):
        sizes.append(len(texts))
        return [[0.1] * 384 for _ in texts]

    ticks = iter(range(0, 1000, 10))
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embeds_on_cpu", lambda: on_cpu)
    monkeypatch.setattr(embedding_backfill, "embed_texts", _embed)
    _seed_unembedded_chunks(200)

    result = embedding_backfill.backfill_missing_embeddings(time_budget_seconds=25, clock=lambda: next(ticks))

    assert sizes == [batch, batch]
    assert result["rest_seconds"] == (120.0 if rests else 0.0)
    before = datetime.now(UTC)
    assert embedding_backfill.continue_backfill(result) is True
    (job,) = jobs_repo().list(kind="corpus-chunks-embed", limit=10)
    if rests:
        delay = (job["run_after"].replace(tzinfo=None) - before.replace(tzinfo=None)).total_seconds()
        assert 110 <= delay <= 130
    else:
        assert job.get("run_after") is None or job["run_after"].replace(tzinfo=None) <= datetime.now(UTC).replace(
            tzinfo=None
        )
