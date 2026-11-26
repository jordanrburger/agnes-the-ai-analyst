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

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, tzinfo=UTC)

    monkeypatch.setattr(embedding_backfill, "datetime", _Fixed)
    monkeypatch.setattr("src.ingest.embeddings.encode_threads", lambda: 1)
    monkeypatch.setattr("src.ingest.embeddings._container_busy", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embeds_on_cpu", lambda: on_cpu)
    monkeypatch.setattr(embedding_backfill, "embed_texts", _embed)
    _seed_unembedded_chunks(200)

    result = embedding_backfill.backfill_missing_embeddings(time_budget_seconds=25, clock=lambda: next(ticks))

    assert sizes == [batch, batch]
    assert result["rest_seconds"] == (120.0 if rests else 0.0)
    assert embedding_backfill.continue_backfill(result) is True
    (job,) = jobs_repo().list(kind="corpus-chunks-embed", limit=10)
    if rests:
        assert job["run_after"].replace(tzinfo=None) == datetime(2026, 1, 1, 0, 2, 0)


@pytest.mark.parametrize(
    ("threads", "percent", "rest"), [(1, 25, 120.0), (2, 25, 280.0), (1, 100, 0.0), (4, 100, 120.0)]
)
def test_the_rest_follows_cpu_seconds_not_wall_time(monkeypatch, threads, percent, rest):
    import src.ingest.embeddings as embeddings

    monkeypatch.setattr(embeddings, "encode_threads", lambda: threads)
    monkeypatch.setattr(embeddings, "background_cpu_percent", lambda: percent)
    monkeypatch.setattr(embeddings, "_container_busy", lambda: True)

    assert embeddings.background_rest_seconds(40.0) == rest


def test_the_pace_rises_while_the_container_is_idle_and_falls_back_when_tasks_wait_for_cpu(monkeypatch, tmp_path):
    import src.ingest.embeddings as embeddings

    pressure, stat = tmp_path / "cpu.pressure", tmp_path / "cpu.stat"
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_PRESSURE", pressure)
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_STAT", stat)
    monkeypatch.setattr(embeddings, "_pace", {"percent": 0, "periods": 0, "throttled": 0})
    monkeypatch.setattr(embeddings, "encode_threads", lambda: 1)
    monkeypatch.setattr(embeddings, "background_cpu_percent", lambda: 25)
    monkeypatch.setattr(embeddings, "background_cpu_ceiling", lambda: 75)

    def rest(waiting: float, periods: int, throttled: int) -> float:
        pressure.write_text(
            f"some avg10={waiting} avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n"
        )
        stat.write_text(f"nr_periods {periods}\nnr_throttled {throttled}\n")
        return round(embeddings.background_rest_seconds(40.0), 1)

    assert [rest(0.0, 100, 0), rest(0.2, 200, 1), rest(0.0, 300, 1), rest(0.0, 400, 1)] == [40.0, 13.3, 13.3, 13.3]
    assert rest(9.0, 500, 1) == 120.0
    assert rest(0.0, 600, 1) == 40.0
    assert rest(0.0, 700, 40) == 120.0
    pressure.unlink()
    stat.unlink()
    assert round(embeddings.background_rest_seconds(40.0), 1) == 120.0
