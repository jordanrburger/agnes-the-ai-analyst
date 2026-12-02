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
def test_cpu_embedding_runs_in_small_batches_and_rests_before_the_next_run(
    e2e_env, monkeypatch, cgroup, on_cpu, batch, rests
):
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
        assert job["run_after"].replace(tzinfo=None) == datetime(2026, 1, 1, 0, 2, 0)  # noqa: DTZ001


@pytest.fixture
def cgroup(monkeypatch, tmp_path):
    import src.ingest.embeddings as embeddings

    files = {name: tmp_path / name for name in ("cpu.pressure", "cpu.stat", "cpu.max")}
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_PRESSURE", files["cpu.pressure"])
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_STAT", files["cpu.stat"])
    monkeypatch.setattr(embeddings, "_CGROUP_CPU_MAX", files["cpu.max"])
    monkeypatch.setattr(embeddings, "_pace", {"percent": 0, "periods": 0, "throttled": 0})
    settings: dict[tuple[str, ...], int] = {}
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: settings.get(keys, default))

    def configure(*, cpus: int = 2, floor: int = 25, ceiling: int | None = 25) -> None:
        files["cpu.max"].write_text(f"{cpus * 100000} 100000\n")
        settings[("search", "embeddings", "background_cpu_percent")] = floor
        settings.pop(("search", "embeddings", "background_cpu_percent_max"), None)
        if ceiling is not None:
            settings[("search", "embeddings", "background_cpu_percent_max")] = ceiling

    def sample(waiting: float = 0.0, periods: int = 100, throttled: int = 0) -> None:
        files["cpu.pressure"].write_text(
            f"some avg10={waiting} avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n"
        )
        files["cpu.stat"].write_text(f"nr_periods {periods}\nnr_throttled {throttled}\n")

    configure()
    sample()
    return configure, sample, files


@pytest.mark.parametrize(("cpus", "percent", "rest"), [(2, 25, 120.0), (4, 25, 280.0), (2, 100, 0.0), (8, 100, 120.0)])
def test_the_rest_follows_cpu_seconds_not_wall_time(cgroup, cpus, percent, rest):
    import src.ingest.embeddings as embeddings

    cgroup[0](cpus=cpus, floor=percent, ceiling=percent)

    assert embeddings.background_rest_seconds(40.0) == rest


def test_the_pace_rises_while_the_container_is_idle_and_falls_back_when_tasks_wait_for_cpu(cgroup):
    import src.ingest.embeddings as embeddings

    configure, sample, files = cgroup
    configure(floor=25, ceiling=75)

    def rest(waiting: float, periods: int, throttled: int) -> float:
        sample(waiting, periods, throttled)
        return round(embeddings.background_rest_seconds(40.0), 1)

    assert [rest(0.0, 100, 0), rest(0.2, 200, 1), rest(0.0, 300, 1), rest(0.0, 400, 1)] == [40.0, 13.3, 13.3, 13.3]
    assert rest(9.0, 500, 1) == 120.0
    assert rest(0.0, 600, 1) == 40.0
    assert rest(0.0, 700, 40) == 120.0
    files["cpu.pressure"].unlink()
    files["cpu.stat"].unlink()
    assert round(embeddings.background_rest_seconds(40.0), 1) == 120.0
    for floor in (10, 25, 60):
        configure(floor=floor, ceiling=None)
        assert embeddings.background_cpu_ceiling() == floor


def test_a_first_run_that_was_throttled_rests_at_the_floor(cgroup):
    import src.ingest.embeddings as embeddings

    configure, sample, _ = cgroup
    configure(floor=25, ceiling=75)
    sample(waiting=0.0, periods=100, throttled=40)

    assert round(embeddings.background_rest_seconds(40.0), 1) == 120.0
