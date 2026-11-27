from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.artifacts.search_models import builtin_config_for
from src.ingest import embeddings as emb
from src.ingest import search_mirror, search_mirror_job
from src.ingest.builtin_models import BUILTIN_MODELS

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _mirror_env(monkeypatch):
    monkeypatch.setattr(emb, "embedding_extra_installed", lambda: True)
    search_mirror_job._move_coarse("")
    search_mirror_job._move_deep("")


def _serving() -> tuple[str, int]:
    dim = emb.embedding_dimension()
    return next(key for key, (_, d) in BUILTIN_MODELS.items() if d == dim), dim


def _other() -> tuple[str, int]:
    key = _serving()[0]
    other = next(k for k in BUILTIN_MODELS if k != key)
    return other, BUILTIN_MODELS[other][1]


def _fp(key: str) -> str:
    return builtin_config_for(key).fingerprint


def _repo():
    from src.repositories import corpus_chunks_repo

    return corpus_chunks_repo()


def _engine():
    from src.db_pg import get_engine

    return get_engine()


def _row(corpus, file, ordinal, text, vector=None):
    return {"corpus_id": corpus, "file_id": file, "ordinal": ordinal, "text": text, "embedding": vector}


def _seed(pg_engine, count, *, corpus="col_a", dim=None, start=1, files=10):
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text, tsv, embedding) "
                "SELECT 'ck_' || lpad(g::text, 8, '0'), :corpus, 'file_' || (g % CAST(:files AS int)), g, 'chunk text ' || g, "
                "to_tsvector('simple', 'chunk text ' || g), "
                "CASE WHEN CAST(:dim AS int) > 0 THEN array_fill(0.5::real, ARRAY[CAST(:dim AS int)]) END "
                "FROM generate_series(CAST(:start AS int), CAST(:stop AS int)) g"
            ),
            {"corpus": corpus, "dim": dim or 0, "start": start, "stop": start + count - 1, "files": files},
        )


def _expected(pg_engine):
    sizes = {dim: _fp(key) for key, (_, dim) in BUILTIN_MODELS.items()}
    docs, vectors = {}, {}
    with pg_engine.connect() as conn:
        for r in conn.execute(sa.text("SELECT id, corpus_id, text, embedding FROM corpus_chunks")):
            docs[r.id] = (r.corpus_id, hashlib.sha256((r.text or "").encode()).hexdigest())
            if r.embedding is not None and len(r.embedding) in sizes:
                vectors[(r.id, sizes[len(r.embedding)])] = list(r.embedding)
        for r in conn.execute(sa.text("SELECT chunk_id, model, embedding FROM corpus_chunk_vectors")):
            vectors[(r.chunk_id, _fp(r.model))] = list(r.embedding)
    return docs, vectors


def _mirrored(pg_engine):
    with pg_engine.connect() as conn:
        docs = {
            r.source_id: (r.owner_ref, r.content_hash)
            for r in conn.execute(
                sa.text(
                    "SELECT source_id, owner_ref, content_hash FROM search_documents WHERE kind = 'collection_chunk'"
                )
            )
        }
        vectors = {
            (r.source_id, r.model): list(r.embedding)
            for r in conn.execute(
                sa.text(
                    "SELECT d.source_id, v.model, v.embedding FROM search_vectors v "
                    "JOIN search_documents d ON d.id = v.doc_id WHERE d.kind = 'collection_chunk'"
                )
            )
        }
    return docs, vectors


def _in_sync(pg_engine) -> bool:
    return _expected(pg_engine) == _mirrored(pg_engine)


def _scalar(pg_engine, sql, **params):
    with pg_engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def _raw(pg_engine, sql, **params):
    with pg_engine.begin() as conn:
        conn.execute(sa.text(sql), params)


def _waits_on_a_row_lock(pg_engine) -> bool:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if _scalar(
            pg_engine,
            "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
            "AND wait_event IN ('transactionid', 'tuple')",
        ):
            return True
        time.sleep(0.1)
    return False


def test_every_writer_leaves_documents_and_vectors_equal_to_the_chunks(state_backend, pg_engine):
    repo = _repo()
    key, dim = _serving()
    other, other_dim = _other()
    vector = [0.25] * dim
    repo.add_many(
        [
            {
                **_row("col_a", "f1", 0, "alpha", vector),
                "section_path": "intro",
                "page": 2,
                "bbox": "b",
                "metadata": "{}",
            },
            _row("col_a", "f1", 1, "beta"),
            _row("col_a", "f2", 0, "gamma", vector),
        ]
    )
    assert _in_sync(pg_engine)
    meta = _scalar(
        pg_engine,
        "SELECT metadata::text FROM search_documents WHERE kind = 'collection_chunk' AND content = 'alpha'",
    )
    assert '"file_id": "f1"' in meta and '"section_path": "intro"' in meta and '"page": 2' in meta

    repo.delete_for_file("f1")
    repo.add_many([_row("col_a", "f1", 0, "alpha changed", vector)])
    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents WHERE content = 'alpha'") == 0

    unembedded = _scalar(pg_engine, "SELECT id FROM corpus_chunks WHERE text = 'gamma'")
    _raw(pg_engine, "UPDATE corpus_chunks SET embedding = NULL WHERE id = :id", id=unembedded)
    _raw(pg_engine, "DELETE FROM search_vectors")
    repo.set_missing_embeddings({unembedded: vector})
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors") == 1

    chunk = _scalar(pg_engine, "SELECT id FROM corpus_chunks WHERE text = 'alpha changed'")
    repo.set_missing_embeddings({chunk: [0.5] * other_dim}, model=other)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors WHERE model = :m", m=_fp(other)) == 1

    repo.drop_retired_vectors(key, 10)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors WHERE model = :m", m=_fp(other)) == 0

    repo.reassign_file_corpus("f2", "col_b")
    assert _scalar(pg_engine, "SELECT owner_ref FROM search_documents WHERE content = 'gamma'") == "col_b"

    repo.delete_for_file("f2")
    repo.delete_for_file("f1")
    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors") == 0


def test_a_new_model_vector_replaces_the_superseded_inline_one(state_backend, pg_engine):
    repo = _repo()
    key, dim = _serving()
    other, other_dim = _other()
    repo.add_many([_row("col_a", "f1", 0, "alpha", [0.1] * dim)])
    chunk = _scalar(pg_engine, "SELECT id FROM corpus_chunks")
    _raw(
        pg_engine,
        "INSERT INTO corpus_chunk_vectors (chunk_id, model, embedding) VALUES (:id, :m, :v)",
        id=chunk,
        m=other,
        v=[0.3] * other_dim,
    )
    repo.drop_retired_vectors(other, 10)
    assert _scalar(pg_engine, "SELECT embedding IS NULL FROM corpus_chunks WHERE id = :id", id=chunk)
    assert _mirrored(pg_engine)[1] == {(chunk, _fp(other)): [0.3] * other_dim}
    assert _in_sync(pg_engine)


def test_a_failing_mirror_never_fails_the_chunk_write_and_the_copy_catches_up(state_backend, pg_engine):
    repo = _repo()
    key, dim = _serving()
    vector = [0.25] * dim
    repo.add_many([_row("col_a", "keep", 0, "kept", vector)])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE search_documents RENAME TO search_documents_off"))
    try:
        repo.add_many([_row("col_a", "f1", 0, "alpha", vector), _row("col_a", "f1", 1, "beta")])
        repo.set_missing_embeddings({_scalar(pg_engine, "SELECT id FROM corpus_chunks WHERE text = 'beta'"): vector})
        repo.reassign_file_corpus("f1", "col_b")
        repo.delete_for_file("keep")
    finally:
        with pg_engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE search_documents_off RENAME TO search_documents"))
    assert _scalar(pg_engine, "SELECT count(*) FROM corpus_chunks") == 2
    assert _scalar(pg_engine, "SELECT count(*) FROM corpus_chunks WHERE corpus_id = 'col_b'") == 2
    assert not _in_sync(pg_engine)

    assert search_mirror_job.run_mirror_job({})["status"] == "ok"
    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents WHERE content = 'kept'") == 0


def test_a_collection_consolidation_moves_the_documents_with_the_chunks(state_backend, pg_engine):
    from src.repositories.sharepoint_collection_consolidation_pg import SharePointCollectionConsolidationPgRepository

    _, dim = _serving()
    with pg_engine.begin() as conn:
        for corpus in ("col_a", "col_b", "col_t"):
            conn.execute(
                sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:c, :c, :c, 'admin1')"),
                {"c": corpus},
            )
    _repo().add_many(
        [_row("col_a", "f1", 0, "alpha", [0.1] * dim), _row("col_b", "f2", 0, "beta"), _row("col_t", "f3", 0, "t")]
    )

    SharePointCollectionConsolidationPgRepository(_engine()).consolidate(
        source_ids=["col_a", "col_b"], target_id="col_t"
    )

    assert _scalar(pg_engine, "SELECT count(DISTINCT owner_ref) FROM search_documents") == 1
    assert _scalar(pg_engine, "SELECT min(owner_ref) FROM search_documents") == "col_t"
    assert _in_sync(pg_engine)


def test_the_copy_fills_a_pre_existing_corpus_in_batches_and_is_idle_afterwards(state_backend, pg_engine):
    key, dim = _serving()
    other, other_dim = _other()
    _seed(pg_engine, 2300, dim=dim)
    _seed(pg_engine, 40, corpus="col_b", start=5000, dim=0)
    _raw(
        pg_engine,
        "INSERT INTO corpus_chunk_vectors (chunk_id, model, embedding) "
        "SELECT id, :m, array_fill(0.7::real, ARRAY[:d]) FROM corpus_chunks WHERE id > 'ck_00000100' AND id <= 'ck_00000130'",
        m=other,
        d=other_dim,
    )
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0

    first = search_mirror_job.run_mirror_job({})

    assert (first["status"], first["synced"], first["remaining"], first["after"]) == ("ok", 2340, False, None)
    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors WHERE model = :m", m=_fp(other)) == 30
    second = search_mirror_job.run_mirror_job({})
    assert (second["status"], second["synced"], second["remaining"]) == ("ok", 0, False)
    assert search_mirror_job.continue_mirror(second) is False


def test_an_empty_source_returns_at_once_and_queues_nothing(state_backend, pg_engine):
    from src.repositories import jobs_repo

    started = time.monotonic()
    result = search_mirror_job.run_mirror_job({})

    assert time.monotonic() - started < 5.0
    assert (result["status"], result["synced"], result["remaining"]) == ("ok", 0, False)
    assert search_mirror_job.continue_mirror(result) is False
    assert jobs_repo().list(kind=search_mirror_job.KIND, limit=10) == []


def test_the_copy_resumes_from_a_handed_cursor_and_queues_one_continuation(state_backend, pg_engine, monkeypatch):
    from src.repositories import jobs_repo

    _, dim = _serving()
    _seed(pg_engine, 2300, dim=dim)
    monkeypatch.setattr(search_mirror_job, "TIME_BUDGET_SECONDS", 0.0)

    first = search_mirror_job.run_mirror_job({"after": "ck_00000500"})

    assert (first["status"], first["synced"], first["remaining"], first["after"]) == ("ok", 1000, True, "ck_00001500")
    docs = _mirrored(pg_engine)[0]
    assert min(docs) == "ck_00000501" and max(docs) == "ck_00001500" and len(docs) == 1000
    assert first["rest_seconds"] > 0
    assert search_mirror_job.continue_mirror(first) is True
    assert search_mirror_job.continue_mirror(first) is False
    (job,) = jobs_repo().list(kind=search_mirror_job.KIND, limit=10)
    assert job["payload_json"] == {"after": "ck_00001500"}
    assert job["run_after"] > datetime.now(UTC)

    monkeypatch.setattr(search_mirror_job, "TIME_BUDGET_SECONDS", 60.0)
    rest = search_mirror_job.run_mirror_job({"after": first["after"]})
    assert (rest["synced"], rest["remaining"]) == (800, False)
    assert len(_mirrored(pg_engine)[0]) == 1800

    fresh = search_mirror_job.run_mirror_job({})
    assert (fresh["synced"], fresh["remaining"]) == (500, False)
    assert _in_sync(pg_engine)


def test_the_copy_deletes_orphans_and_repairs_a_missing_vector_a_stale_hash_and_an_owner(state_backend, pg_engine):
    _, dim = _serving()
    _seed(pg_engine, 60, dim=dim)
    assert search_mirror_job.run_mirror_job({})["synced"] == 60
    _raw(pg_engine, "DELETE FROM corpus_chunks WHERE id <= 'ck_00000010'")
    _raw(
        pg_engine,
        "DELETE FROM search_vectors WHERE doc_id IN (SELECT id FROM search_documents WHERE source_id = 'ck_00000020')",
    )
    _raw(pg_engine, "UPDATE search_documents SET content_hash = 'stale' WHERE source_id = 'ck_00000030'")
    _raw(pg_engine, "UPDATE search_documents SET owner_ref = 'col_x' WHERE source_id = 'ck_00000040'")
    _raw(pg_engine, "UPDATE corpus_chunks SET embedding = NULL WHERE id = 'ck_00000050'")
    assert not _in_sync(pg_engine)

    result = search_mirror_job.run_mirror_job({})

    assert (result["status"], result["synced"]) == ("ok", 14)
    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 50
    assert _scalar(pg_engine, "SELECT count(*) FROM search_vectors") == 49


def test_a_probe_after_a_restart_skips_the_copied_prefix_and_resumes_at_the_frontier(
    state_backend, pg_engine, monkeypatch
):
    _, dim = _serving()
    monkeypatch.setattr(search_mirror, "BLOCK", 500)
    _seed(pg_engine, 3000, dim=dim)
    copied = [f"ck_{n:08d}" for n in range(1, 1501)]
    search_mirror.repair(_engine(), copied)

    result = search_mirror_job.run_mirror_job({})

    assert (result["status"], result["synced"], result["remaining"]) == ("ok", 1500, False)
    assert search_mirror_job._positions() == ("ck_00001500", "")
    assert _in_sync(pg_engine)


def test_an_idle_probe_finds_a_missing_vector_that_the_document_counts_cannot_show(state_backend, pg_engine):
    _, dim = _serving()
    _seed(pg_engine, 40, dim=dim)
    assert search_mirror_job.run_mirror_job({})["synced"] == 40
    _raw(
        pg_engine,
        "DELETE FROM search_vectors WHERE doc_id IN (SELECT id FROM search_documents WHERE source_id = 'ck_00000025')",
    )

    result = search_mirror_job.run_mirror_job({})

    assert (result["status"], result["synced"], result["remaining"]) == ("ok", 1, False)
    assert _in_sync(pg_engine)


def test_an_unexpected_error_is_surfaced_and_leaves_the_cursors_alone(state_backend, pg_engine):
    _, dim = _serving()
    _seed(pg_engine, 30, dim=dim)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE search_vectors RENAME TO search_vectors_off"))
    try:
        with pytest.raises(sa.exc.ProgrammingError, match="search_vectors"):
            search_mirror_job.run_mirror_job({})
    finally:
        with pg_engine.begin() as conn:
            conn.execute(sa.text("ALTER TABLE search_vectors_off RENAME TO search_vectors"))

    assert search_mirror_job._positions() == ("", "")
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0
    assert search_mirror_job.run_mirror_job({})["synced"] == 30


def test_a_statement_timeout_is_a_normal_retry_that_logs_one_line(state_backend, pg_engine, monkeypatch, caplog):
    _, dim = _serving()
    _seed(pg_engine, 30, dim=dim)
    monkeypatch.setattr(search_mirror, "STATEMENT_TIMEOUT", "200ms")

    with pg_engine.connect() as holder:
        holder.execute(sa.text("LOCK TABLE corpus_chunks IN ACCESS EXCLUSIVE MODE"))
        with caplog.at_level(logging.WARNING):
            timed_out = search_mirror_job.run_mirror_job({})
        holder.rollback()

    assert (timed_out["status"], timed_out["remaining"], timed_out["rest_seconds"]) == ("timeout", True, 300.0)
    assert "statement timeout" in timed_out["error"]
    assert len([r for r in caplog.records if "collections search mirror" in r.getMessage()]) == 1
    assert search_mirror_job.continue_mirror(timed_out) is True
    monkeypatch.setattr(search_mirror, "STATEMENT_TIMEOUT", "30s")
    assert search_mirror_job.run_mirror_job({})["synced"] == 30


@pytest.fixture
def disk_settings(state_backend, monkeypatch):
    import yaml

    from app.instance_config import _overlay_file, reset_cache
    from app.secrets import _state_dir

    monkeypatch.delenv("STATE_DIR", raising=False)
    overlay = _overlay_file(_state_dir())
    overlay.parent.mkdir(parents=True, exist_ok=True)
    before = overlay.read_text() if overlay.exists() else None

    def guard(**settings):
        current = yaml.safe_load(before or "") or {}
        current["disk_guard"] = settings
        overlay.write_text(yaml.safe_dump(current))
        reset_cache()

    yield guard
    if before is None:
        overlay.unlink(missing_ok=True)
    else:
        overlay.write_text(before)
    reset_cache()


def test_the_disk_guard_stops_the_copy_below_its_floor_and_lets_it_run_above(pg_engine, caplog, disk_settings):
    _, dim = _serving()
    _seed(pg_engine, 30, dim=dim)

    disk_settings(floor_pct=100)
    with caplog.at_level(logging.WARNING):
        stopped = search_mirror_job.run_mirror_job({})
    assert (stopped["status"], stopped["synced"], stopped["remaining"]) == ("low_disk", 0, True)
    assert stopped["free_bytes"] < stopped["floor_bytes"] and "waiting_for_disk" in stopped["reason"]
    assert len([r for r in caplog.records if "not started after 0 chunks" in r.getMessage()]) == 1
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0

    disk_settings(floor_gib=0.001, floor_pct=0.001)
    assert search_mirror_job.run_mirror_job({})["synced"] == 30
    assert _in_sync(pg_engine)


def test_the_copy_refuses_to_start_when_its_estimate_does_not_fit_above_the_floor(
    pg_engine, monkeypatch, disk_settings
):
    import os
    import shutil

    from src.ingest import search_mirror_disk

    _, dim = _serving()
    _seed(pg_engine, 3000, dim=dim)
    with pg_engine.execution_options(isolation_level="AUTOCOMMIT").connect() as conn:
        conn.execute(sa.text("ANALYZE corpus_chunks"))
    disk_settings(floor_gib=0.001, floor_pct=0.001)
    free = shutil.disk_usage(os.environ["DATA_DIR"]).free
    monkeypatch.setattr(search_mirror_disk, "FALLBACK_BYTES_PER_CHUNK", free // 2500)

    refused = search_mirror_job.run_mirror_job({})

    assert (refused["status"], refused["synced"], refused["remaining"], refused["preflight"]) == (
        "low_disk",
        0,
        True,
        True,
    )
    assert refused["bytes_per_chunk"] == free // 2500
    assert refused["needed_bytes"] > refused["free_bytes"] - refused["floor_bytes"]
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0


def test_a_batch_is_reserved_at_the_per_chunk_figure_even_when_nothing_is_estimated_to_copy(
    pg_engine, monkeypatch, disk_settings
):
    import os
    import shutil

    from src.ingest import search_mirror_disk

    _, dim = _serving()
    _seed(pg_engine, 30, dim=dim)
    disk_settings(floor_gib=0.001, floor_pct=0.001)
    free = shutil.disk_usage(os.environ["DATA_DIR"]).free
    monkeypatch.setattr(search_mirror_disk, "FALLBACK_BYTES_PER_CHUNK", free // 500)

    refused = search_mirror_job.run_mirror_job({})

    assert (refused["status"], refused["synced"]) == ("low_disk", 0)
    assert refused["needed_bytes"] == search_mirror.BATCH * (free // 500)


def _analyze(pg_engine):
    with pg_engine.execution_options(isolation_level="AUTOCOMMIT").connect() as conn:
        for table in ("corpus_chunks", "search_documents", "search_vectors"):
            conn.execute(sa.text(f"ANALYZE {table}"))


def test_the_per_chunk_estimate_is_the_fallback_until_enough_documents_are_mirrored(state_backend, pg_engine):
    from src.ingest.search_mirror_disk import FALLBACK_BYTES_PER_CHUNK, open_disk

    _, dim = _serving()
    _seed(pg_engine, 40, dim=dim)
    search_mirror_job.run_mirror_job({})
    _analyze(pg_engine)

    assert open_disk(_engine()).bytes_per_chunk == FALLBACK_BYTES_PER_CHUNK == 14 * 1024


def test_the_per_chunk_estimate_follows_the_real_tables_once_5000_documents_are_mirrored(
    pg_engine, monkeypatch, disk_settings
):
    import os
    import shutil

    from src.ingest import search_mirror_disk

    _, dim = _serving()
    _seed(pg_engine, 5200, dim=dim)
    search_mirror_job.run_mirror_job({"after": "ck_00000000"})
    _analyze(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 5200
    monkeypatch.setattr(search_mirror_disk, "MIN_BYTES_PER_CHUNK", 7777)
    monkeypatch.setattr(search_mirror_disk, "MAX_BYTES_PER_CHUNK", 7777)
    assert search_mirror_disk.open_disk(_engine()).bytes_per_chunk == 7777

    _seed(pg_engine, 3000, start=10_000, dim=dim)
    _analyze(pg_engine)
    disk_settings(floor_gib=0.001, floor_pct=0.001)
    free = shutil.disk_usage(os.environ["DATA_DIR"]).free
    monkeypatch.setattr(search_mirror_disk, "MIN_BYTES_PER_CHUNK", free // 2500)
    monkeypatch.setattr(search_mirror_disk, "MAX_BYTES_PER_CHUNK", free // 2500)

    refused = search_mirror_job.run_mirror_job({})

    assert (refused["status"], refused["preflight"], refused["bytes_per_chunk"]) == ("low_disk", True, free // 2500)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 5200


@pytest.mark.parametrize("volume", [None, "/no/such/volume"])
def test_a_volume_whose_free_space_cannot_be_read_stops_the_copy_instead_of_letting_it_run(volume):
    from src.ingest.search_mirror_disk import DISK_UNKNOWN, Disk

    verdict = Disk(volume, 0, 1).verdict(1)

    assert verdict is not None and verdict.status == DISK_UNKNOWN and "cannot be read" in verdict.reason


@pytest.mark.parametrize(
    ("url", "data_directory", "expected"),
    [
        ("postgresql+psycopg://u:p@db.example.com/x", None, None),
        ("postgresql+psycopg://u:p@db.example.com/x", "/no/such/dir", None),
        ("postgresql+psycopg://u:p@postgres:5432/x", "/var/lib/postgresql/data", "/data"),
        ("postgresql+psycopg://u:p@localhost/x", None, "/data"),
        ("postgresql+psycopg://u:p@/x?host=/var/run/postgresql", None, "/data"),
        ("postgresql+psycopg://u:p@db.example.com/x", "/", "/"),
    ],
)
def test_the_volume_to_read_is_the_servers_own_or_the_data_disk_of_a_local_server(url, data_directory, expected):
    from src.ingest.search_mirror_disk import volume_path

    assert volume_path(sa.engine.make_url(url), data_directory, "/data") == expected


def test_a_writer_and_a_second_connection_lock_chunk_rows_in_one_order(state_backend, pg_engine):
    repo = _repo()
    with pg_engine.begin() as conn:
        for chunk_id in ("ck_c", "ck_b", "ck_a"):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) VALUES (:id, 'col_a', 'f', 0, 't')"
                ),
                {"id": chunk_id},
            )
    search_mirror_job.run_mirror_job({})
    failures: list[BaseException] = []

    def delete():
        try:
            repo.delete_for_file("f")
        except BaseException as exc:
            failures.append(exc)

    with pg_engine.connect() as other:
        other.execute(sa.text("SET lock_timeout = '20s'"))
        search_mirror.lock_chunks(other, ["ck_a"])
        thread = threading.Thread(target=delete)
        thread.start()
        assert _waits_on_a_row_lock(pg_engine)
        search_mirror.lock_chunks(other, ["ck_c"])
        other.commit()
    thread.join(60.0)

    assert not thread.is_alive() and failures == []
    assert _scalar(pg_engine, "SELECT count(*) FROM corpus_chunks") == 0
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0


def test_a_consolidation_locks_chunk_rows_in_the_order_a_repair_does(state_backend, pg_engine):
    from src.repositories.sharepoint_collection_consolidation_pg import SharePointCollectionConsolidationPgRepository

    with pg_engine.begin() as conn:
        for corpus in ("col_a", "col_t"):
            conn.execute(
                sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:c, :c, :c, 'admin1')"),
                {"c": corpus},
            )
        for chunk_id in ("ck_c", "ck_b", "ck_a"):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) VALUES (:id, 'col_a', 'f', 0, 't')"
                ),
                {"id": chunk_id},
            )
    search_mirror_job.run_mirror_job({})
    failures: list[BaseException] = []

    def consolidate():
        try:
            SharePointCollectionConsolidationPgRepository(_engine()).consolidate(
                source_ids=["col_a"], target_id="col_t"
            )
        except BaseException as exc:
            failures.append(exc)

    with pg_engine.connect() as other:
        other.execute(sa.text("SET lock_timeout = '20s'"))
        search_mirror.lock_chunks(other, ["ck_a"])
        thread = threading.Thread(target=consolidate)
        thread.start()
        assert _waits_on_a_row_lock(pg_engine)
        search_mirror.lock_chunks(other, ["ck_c"])
        other.commit()
    thread.join(60.0)

    assert not thread.is_alive() and failures == []
    assert _scalar(pg_engine, "SELECT count(*) FROM corpus_chunks WHERE corpus_id = 'col_t'") == 3
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents WHERE owner_ref = 'col_t'") == 3


def test_a_repair_never_writes_a_version_older_than_the_committed_source(state_backend, pg_engine):
    repo = _repo()
    _, dim = _serving()
    _seed(pg_engine, 20, dim=dim)
    window = search_mirror.scan(_engine(), "")
    assert len(window.drifted) == 20

    repo.delete_for_file("file_3")
    _raw(pg_engine, "UPDATE corpus_chunks SET text = 'rewritten', tsv = NULL WHERE id = 'ck_00000004'")
    search_mirror.repair(_engine(), window.drifted)

    assert _in_sync(pg_engine)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 18
    assert _scalar(pg_engine, "SELECT content FROM search_documents WHERE source_id = 'ck_00000004'") == "rewritten"


def test_a_repair_that_waits_on_a_writers_row_lock_backs_off_and_the_job_reports_busy(
    state_backend, pg_engine, monkeypatch
):
    _, dim = _serving()
    _seed(pg_engine, 5, dim=dim)
    monkeypatch.setattr(search_mirror, "LOCK_TIMEOUT", "300ms")

    with pg_engine.connect() as writer:
        search_mirror.lock_chunks(writer, ["ck_00000003"])
        busy = search_mirror_job.run_mirror_job({})
        writer.rollback()

    assert (busy["status"], busy["remaining"], busy["synced"]) == ("busy", True, 0)
    assert _scalar(pg_engine, "SELECT count(*) FROM search_documents") == 0
    assert search_mirror_job.run_mirror_job({})["synced"] == 5


def test_a_finished_collection_write_job_queues_one_mirror_job(state_backend, pg_engine):
    from app.worker.runtime import _maybe_run_collections_mirror
    from src.repositories import jobs_repo

    _maybe_run_collections_mirror({"id": "j1", "kind": "corpus-extraction"}, {})
    _maybe_run_collections_mirror({"id": "j2", "kind": "corpus-extraction-shard"}, {})
    _maybe_run_collections_mirror({"id": "j3", "kind": "data-refresh"}, {})

    assert [j["kind"] for j in jobs_repo().list(kind=search_mirror_job.KIND, limit=10)] == [search_mirror_job.KIND]
    _maybe_run_collections_mirror(
        {"id": "j4", "kind": search_mirror_job.KIND}, {"remaining": True, "after": "ck_1", "rest_seconds": 5.0}
    )
    assert len(jobs_repo().list(kind=search_mirror_job.KIND, limit=10)) == 1
