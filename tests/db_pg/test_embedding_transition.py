from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.ingest import embeddings as emb
from src.knowledge_repository.indexer import VectorSource
from src.repositories import ops_export_repo
from tests.helpers.read_scope import collection_scope

SMALL = [0.1] * 384
LARGE = [0.2] * 1024


@pytest.fixture
def world(pg_engine_at_head, monkeypatch):
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES ('c1', 'c', 'C', 'u')"))
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, file_type) "
                "VALUES ('f1', 'c1', 'd.txt', 'abc', 'txt')"
            )
        )
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(emb, "TRANSITION_READY", True)
    monkeypatch.setattr(emb, "_source_repos", lambda: [_repos()[0]])
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-m3")
    monkeypatch.setattr("src.ingest.embedding_backfill.target_model_key", lambda: "bge-m3")
    emb.reset_serving_cache()
    yield pg_engine_at_head
    emb.reset_serving_cache()


def _chunk(engine, chunk_id, vector, text="some text"):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text, embedding) "
                "VALUES (:id, 'c1', 'f1', 0, :text, :v)"
            ),
            {"id": chunk_id, "v": vector, "text": text},
        )


def _repos():
    from src.repositories import corpus_chunks_repo, embedding_serving_repo

    return corpus_chunks_repo(), embedding_serving_repo()


def test_the_fill_position_survives_and_a_new_target_drops_the_others(world):
    _, state = _repos()
    key = "BAAI/bge-m3#1024"
    assert state.search() is None
    state.set_search(key)
    assert state.search() == key

    assert (state.fill(key)["after_id"], state.fill(key)["found"], state.fill(key)["done"]) == (None, 0, False)
    state.advance_fill(key, "ck_5", 3)
    state.advance_fill(key, "ck_9", 2)
    assert (state.fill(key)["after_id"], state.fill(key)["found"]) == ("ck_9", 5)
    state.finish_fill(key)
    assert state.fill(key)["done"] is True
    state.restart_fill(key)
    assert (state.fill(key)["after_id"], state.fill(key)["found"], state.fill(key)["done"]) == (None, 0, False)

    state.fill("old#384")
    state.drop_fills(keep=key)
    with world.connect() as conn:
        assert conn.execute(sa.text("SELECT model FROM embedding_fill")).scalars().all() == [key]


def test_stored_vectors_keep_serving_their_model_when_the_target_changes(world):
    _chunk(world, "ck1", SMALL)
    chunks, state = _repos()

    assert emb.serving_model_key() == "bge-small"
    assert state.get() == "bge-small"
    assert chunks.list_embeddings_for_ids(collection_scope(["c1"]), ["ck1"]) == {"ck1": pytest.approx(SMALL)}
    assert chunks.has_missing_embeddings("bge-m3") is True


def test_an_instance_with_nothing_stored_serves_the_target_at_once(world):
    _, state = _repos()

    assert emb.serving_model_key() == "bge-m3"
    assert state.get() == "bge-m3"


def test_the_target_vectors_take_over_in_one_step_when_none_is_missing(world):
    _chunk(world, "ck1", SMALL)
    _chunk(world, "ck2", SMALL)
    chunks, state = _repos()
    scope = collection_scope(["c1"])
    assert emb.serving_model_key() == "bge-small"

    assert chunks.set_missing_embeddings({"ck1": LARGE}, model="bge-m3") == 1
    assert emb.promote_if_complete() is False
    assert chunks.list_embeddings_for_ids(scope, ["ck1", "ck2"]) == {
        "ck1": pytest.approx(SMALL),
        "ck2": pytest.approx(SMALL),
    }

    assert chunks.set_missing_embeddings({"ck2": LARGE}, model="bge-m3") == 1
    assert emb.promote_if_complete() is True
    assert state.get() == "bge-m3"
    assert chunks.list_embeddings_for_ids(scope, ["ck1", "ck2"]) == {
        "ck1": pytest.approx(LARGE),
        "ck2": pytest.approx(LARGE),
    }
    assert chunks.list_missing_embeddings(after_id=None, limit=10, model="bge-m3") == []


def _missing_query(chunks, model):
    sent = []

    def capture(conn, cursor, statement, *args):
        if "FROM corpus_chunks c WHERE" in statement:
            sent.append(statement)

    sa.event.listen(chunks._engine, "before_cursor_execute", capture)
    try:
        ids = [r["id"] for r in chunks.list_missing_embeddings(after_id=None, limit=10, model=model)]
    finally:
        sa.event.remove(chunks._engine, "before_cursor_execute", capture)
    (statement,) = sent
    return ids, "cardinality(" in statement


def test_the_legacy_model_backfill_finds_missing_chunks_without_reading_every_stored_vector(world):
    _chunk(world, "ck1", SMALL)
    _chunk(world, "ck2", None)
    chunks, state = _repos()
    assert emb.serving_model_key() == "bge-small"

    assert _missing_query(chunks, "bge-small") == (["ck2"], False)
    assert _missing_query(chunks, "bge-m3") == (["ck1", "ck2"], True)

    state.set("bge-m3")
    emb.reset_serving_cache()
    _chunk(world, "ck3", LARGE)
    assert _missing_query(chunks, "bge-small") == (["ck2", "ck3"], True)


def test_the_missing_chunk_query_uses_the_partial_index_only_without_the_length_check(world):
    chunks, _ = _repos()
    with world.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text, embedding) "
                "SELECT 'ck' || lpad(i::text, 6, '0'), 'c1', 'f1', i, 'text', "
                "CASE WHEN i <= 5000 THEN array_fill(0.1::real, ARRAY[384]) END FROM generate_series(1, 5200) i"
            )
        )
        conn.execute(sa.text("ANALYZE corpus_chunks"))
    for model, uses_index in (("bge-small", True), ("bge-m3", False), ("BAAI/bge-m3#8", True)):
        clause, params = chunks._missing_filter(model)
        with world.begin() as conn:
            plan = "\n".join(
                row[0]
                for row in conn.execute(
                    sa.text(
                        f"EXPLAIN SELECT id, text FROM corpus_chunks c WHERE {clause} AND id > :after "
                        "ORDER BY id LIMIT 10"
                    ),
                    {"after": "", **params},
                )
            )
        assert ("idx_corpus_chunks_missing_embedding" in plan) is uses_index


def test_the_serving_model_backfill_stores_its_vectors_in_the_chunk_row(world):
    _chunk(world, "ck0", SMALL)
    _chunk(world, "ck1", None)
    _chunk(world, "ck2", None)
    chunks, _ = _repos()
    assert emb.serving_model_key() == "bge-small"

    assert chunks.set_missing_embeddings({"ck1": SMALL}, model="bge-small") == 1
    assert chunks.set_missing_embeddings({"ck2": LARGE}, model="bge-m3") == 1

    with world.begin() as conn:
        legacy = dict(conn.execute(sa.text("SELECT id, embedding IS NOT NULL FROM corpus_chunks")).all())
        beside = conn.execute(sa.text("SELECT chunk_id, model FROM corpus_chunk_vectors")).all()
    assert legacy == {"ck0": True, "ck1": True, "ck2": False}
    assert beside == [("ck2", "bge-m3")]


def test_a_stored_vector_of_another_model_is_not_served_as_the_serving_one(world, monkeypatch):
    _chunk(world, "ck1", SMALL)
    chunks, state = _repos()
    state.set("bge-m3")
    emb.reset_serving_cache()

    assert chunks.list_embeddings_for_ids(collection_scope(["c1"]), ["ck1"]) == {}


def test_the_backfill_builds_the_target_model_beside_the_serving_one_and_flips_at_the_end(world, monkeypatch):
    from src.ingest import embedding_backfill

    _chunk(world, "ck1", SMALL)
    _, state = _repos()
    asked = []

    def embed(texts, model_key=None):
        asked.append(model_key)
        return [LARGE for _ in texts]

    monkeypatch.setattr(embedding_backfill, "embed_texts", embed)
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    assert emb.serving_model_key() == "bge-small"

    result = embedding_backfill.backfill_missing_embeddings()

    assert result["embedded"] == 1
    assert asked == ["bge-m3"]
    assert state.get() == "bge-m3"
    with world.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM corpus_chunk_vectors WHERE model = 'bge-m3'")).scalar() == 1


@pytest.mark.parametrize(
    ("ready", "endpoint", "enabled"),
    [(False, False, False), (True, True, False), (True, False, True), (False, True, False)],
)
def test_the_transition_runs_only_when_ready_and_without_an_endpoint(monkeypatch, ready, endpoint, enabled):
    monkeypatch.setattr(emb, "TRANSITION_READY", ready)
    config = SimpleNamespace(model="m", revision="", dimensions=8)
    monkeypatch.setattr(emb, "_endpoint_config", lambda: config if endpoint else None)
    monkeypatch.setattr(emb, "_search_key", lambda: "m#8" if endpoint else emb.BUILTIN_SEARCH)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-m3")

    assert emb.transition_enabled() is enabled
    if not enabled:
        assert emb.serving_model_key() == "bge-m3"
        assert emb.vector_model_key() is None


def _axis(size, index):
    return [1.0 if i == index else 0.0 for i in range(size)]


def test_a_collection_search_ranks_with_the_serving_model_before_and_after_the_flip(world, monkeypatch):
    from src.ingest import retrieval

    _chunk(world, "ck1", _axis(384, 0), text="quarterly revenue report")
    _chunk(world, "ck2", _axis(384, 1), text="quarterly revenue report")
    chunks, _ = _repos()
    queries = {"bge-small": _axis(384, 1), "bge-m3": _axis(1024, 0)}
    monkeypatch.setattr(retrieval, "embed_query", lambda text: queries[emb.serving_model_key()])
    scope = collection_scope(["c1"])

    before = retrieval.search(scope, "quarterly revenue report", k=2)

    chunks.set_missing_embeddings({"ck1": _axis(1024, 0), "ck2": _axis(1024, 1)}, model="bge-m3")
    assert emb.promote_if_complete() is True
    after = retrieval.search(scope, "quarterly revenue report", k=2)

    assert [r["chunk_id"] for r in before][0] == "ck2"
    assert [r["chunk_id"] for r in after][0] == "ck1"


def test_an_unreadable_serving_row_keeps_the_last_known_model_and_falls_back_to_the_target(world, monkeypatch):
    _chunk(world, "ck1", SMALL)
    assert emb.serving_model_key() == "bge-small"

    def unreadable(target):
        raise RuntimeError("database down")

    monkeypatch.setattr(emb, "_stored_serving", unreadable)
    monkeypatch.setattr(emb, "SERVING_TTL_S", 0.0)
    assert emb.serving_model_key() == "bge-small"

    emb.reset_serving_cache()
    assert emb.serving_model_key() == "bge-m3"


def test_only_the_active_sources_are_asked_and_each_answers_the_two_questions_it_depends_on(
    pg_engine_at_head, monkeypatch
):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: None)
    assert len(emb._source_repos()) == 2

    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: True)
    assert "VectorSource" in [type(source).__name__ for source in emb._source_repos()]
    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: False)
    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: {})
    assert "VectorSource" not in [type(source).__name__ for source in emb._source_repos()]
    assert len(emb._source_repos()) == 3

    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: True)
    sources = emb._source_repos()
    assert len(sources) == 4
    for source in sources:
        assert isinstance(source.stored_models(), set), type(source).__name__
        assert isinstance(source.has_missing_embeddings("bge-m3"), bool), type(source).__name__


def test_the_package_fingerprint_changes_when_the_serving_model_flips(world):
    from src.knowledge_packaging import corpus_fingerprint

    _chunk(world, "ck1", SMALL)
    chunks, _ = _repos()
    before = corpus_fingerprint("c1")

    chunks.set_missing_embeddings({"ck1": LARGE}, model="bge-m3")
    assert emb.promote_if_complete() is True

    assert corpus_fingerprint("c1") != before


@pytest.fixture
def memory(world, monkeypatch):
    from src.knowledge_repository.reader import RepositoryReader
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    monkeypatch.setattr(emb, "_source_repos", lambda: [_repos()[0], VectorSource()])
    with world.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_repository_files (user_id, path, blob_sha, commit_sha, visibility) "
                "VALUES ('u1', 'a.md', 'b', 'c', 'private')"
            )
        )
        for ordinal, vector in enumerate((SMALL, SMALL)):
            conn.execute(
                sa.text(
                    "INSERT INTO knowledge_repository_chunks (user_id, path, ordinal, text, tsv, embedding) "
                    "VALUES ('u1', 'a.md', :o, 'alpha beta', to_tsvector('simple', 'alpha beta'), :v)"
                ),
                {"o": ordinal, "v": vector},
            )
    return index, RepositoryReader.indexer("u1"), RepositoryReader.owner("u1")


def _memory_vectors(index, owner):
    return [len(row["embedding"]) for row in index.search_candidates(reader=owner, query="alpha")]


def test_memory_queries_keep_the_stored_model_until_every_note_has_the_target_vector(memory):
    index, indexer, owner = memory
    assert emb.serving_model_key() == "bge-small"
    assert _memory_vectors(index, owner) == [384, 384]
    assert VectorSource().has_missing_embeddings("bge-m3") is True

    rows = index.list_missing_embeddings(reader=indexer, model="bge-m3", limit=10)
    assert len(rows) == 2
    assert index.set_missing_embeddings({rows[0]["id"]: LARGE}, reader=indexer, model="bge-m3") == 1
    assert emb.promote_if_complete() is False
    assert _memory_vectors(index, owner) == [384, 384]
    assert index.paths_with_other_embeddings(reader=indexer, dimension=1024, model="bge-m3") == ["a.md"]
    assert index.set_missing_embeddings({rows[0]["id"]: LARGE}, reader=indexer, model="bge-m3") == 0
    with pytest.raises(ValueError):
        index.set_missing_embeddings({rows[1]["id"]: SMALL}, reader=indexer, model="bge-m3")

    assert index.set_missing_embeddings({rows[1]["id"]: LARGE}, reader=indexer, model="bge-m3") == 1
    assert emb.promote_if_complete() is True
    assert _memory_vectors(index, owner) == [1024, 1024]
    assert index.paths_with_other_embeddings(reader=indexer, dimension=1024, model="bge-m3") == []
    assert VectorSource().stored_models() == {"bge-small", "bge-m3"}


def test_the_index_job_fills_the_target_vectors_and_then_switches_the_model(memory, world, monkeypatch):
    from src.knowledge_repository import indexer

    index, indexer_reader, owner = memory
    monkeypatch.setattr("src.ingest.embeddings.embed_builtin_texts", lambda texts, model_key=None: [LARGE] * len(texts))
    assert emb.serving_model_key() == "bge-small"

    assert indexer.fill_target_vectors("u1") is None

    assert emb.serving_model_key() == "bge-m3"
    assert _memory_vectors(index, owner) == [1024, 1024]

    with world.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_repository_chunks (user_id, path, ordinal, text, tsv, embedding) "
                "VALUES ('u1', 'a.md', 5, 'alpha late', to_tsvector('simple', 'alpha late'), :v)"
            ),
            {"v": SMALL},
        )
    assert indexer.fill_target_vectors("u1") is None
    assert VectorSource().has_missing_embeddings("bge-m3") is False


def test_an_unavailable_embedder_stores_nothing_and_asks_for_no_continuation(memory, monkeypatch):
    from src.knowledge_repository import indexer

    monkeypatch.setattr("src.ingest.embeddings.embed_builtin_texts", lambda texts, model_key=None: None)

    assert indexer.fill_target_vectors("u1") is None
    assert emb.serving_model_key() == "bge-small"


def test_a_long_fill_continues_after_a_rest_and_the_sweep_uses_the_same_continuation_key(memory, monkeypatch):
    from src.knowledge_repository import indexer

    memory[0].sync_search_index("u1")

    queued = []
    monkeypatch.setattr(indexer, "FILL_BATCH", 1)
    monkeypatch.setattr(indexer, "FILL_SECONDS", 0.0)
    monkeypatch.setattr(indexer, "enqueue", lambda *args, **kwargs: queued.append((args, kwargs)))
    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: True)
    monkeypatch.setattr(
        "src.repositories.knowledge_repository_index_pg.KnowledgeRepositoryIndexPgRepository.owners_with_stale_labels",
        lambda self, **kwargs: [],
    )

    rest = indexer.fill_target_vectors("u1")
    assert rest is not None and rest >= 0
    indexer.continue_fill({"payload_json": {"user_id": "u1"}}, {"fill_rest_seconds": rest})
    assert [(args[0], kwargs["follow_up"]) for args, kwargs in queued] == [("u1", "fill")]
    assert queued[0][1]["run_after"] is not None

    queued.clear()
    assert indexer.run_relabel_sweep({})["queued"] == 1
    assert [(args[0], kwargs.get("follow_up")) for args, kwargs in queued] == [("u1", "fill")]


def test_note_ranking_follows_the_serving_model_before_and_after_the_flip(memory, world):
    from src.ingest.retrieval import rank_chunks

    index, indexer_reader, owner = memory
    with world.begin() as conn:
        for ordinal, axis in ((0, 0), (1, 1)):
            conn.execute(
                sa.text("UPDATE knowledge_repository_chunks SET embedding = :v WHERE user_id = 'u1' AND ordinal = :o"),
                {"v": _axis(384, axis), "o": ordinal},
            )
        ids = dict(
            conn.execute(sa.text("SELECT ordinal, id FROM knowledge_repository_chunks WHERE user_id = 'u1'")).all()
        )
    queries = {"bge-small": _axis(384, 1), "bge-m3": _axis(1024, 0)}

    def first():
        candidates = index.search_candidates(reader=owner, query="alpha")
        ranked, _ = rank_chunks(candidates, "alpha", k=2, q_vec=queries[emb.serving_model_key()], builtin_vectors=True)
        return ranked[0][1]["id"]

    before = first()
    index.set_missing_embeddings(
        {ids[0]: _axis(1024, 0), ids[1]: _axis(1024, 1)}, reader=indexer_reader, model="bge-m3"
    )
    assert emb.promote_if_complete() is True

    assert (before, first()) == (ids[1], ids[0])


def test_a_finished_fill_queues_one_delayed_continuation_in_the_real_job_queue(memory, world, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.worker.runtime import _maybe_continue_note_fill
    from src.knowledge_repository import indexer

    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(indexer, "datetime", _Fixed)
    job = {"kind": "knowledge-repository-index", "payload_json": {"user_id": "u1"}}
    result = {"status": "current", "fill_rest_seconds": 600.0}

    def queued():
        with world.connect() as conn:
            return conn.execute(
                sa.text("SELECT idempotency_key, run_after FROM jobs WHERE kind = 'knowledge-repository-index'")
            ).all()

    _maybe_continue_note_fill({"kind": "corpus-chunks-embed", "payload_json": {"user_id": "u1"}}, result)
    assert queued() == []

    _maybe_continue_note_fill(job, result)
    _maybe_continue_note_fill(job, result)

    rows = queued()
    assert [(r[0], r[1]) for r in rows] == [("knowledge-repository-index:u1:fill", now + timedelta(seconds=600))]


def _count(engine, sql):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql)).scalar()


def _age_serving(engine):
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE embedding_serving SET updated_at = now() - interval '1 hour'"))


def test_the_old_vectors_go_only_after_the_flip_and_only_where_the_new_one_exists(memory, world, monkeypatch):
    from src.ingest import embedding_backfill
    from src.knowledge_repository.reader import RepositoryReader

    index, indexer, _ = memory
    chunks, state = _repos()
    _chunk(world, "ck1", SMALL)
    _chunk(world, "ck2", SMALL)
    monkeypatch.setattr(emb, "_retiring_sources", lambda: [chunks, VectorSource()])
    monkeypatch.setattr(emb, "RETIRE_BATCH", 1)
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    monkeypatch.setattr(embedding_backfill, "embed_texts", lambda texts, model_key=None: [LARGE for _ in texts])

    assert emb.retire_old_vectors() is False
    assert _count(world, "SELECT count(*) FROM corpus_chunks WHERE embedding IS NOT NULL") == 2

    chunks.set_missing_embeddings({"ck1": LARGE}, model="bge-m3")
    note_ids = [row["id"] for row in index.list_missing_embeddings(reader=indexer, model="bge-m3", limit=10)]
    index.set_missing_embeddings({note_ids[0]: LARGE}, reader=indexer, model="bge-m3")
    for note_id in note_ids:
        index.set_missing_embeddings({note_id: SMALL}, reader=indexer, model="bge-small")
    state.set("bge-m3")
    emb.reset_serving_cache()

    result = embedding_backfill.backfill_missing_embeddings()
    assert (result["remaining"], result["rest_seconds"] >= emb.SERVING_TTL_S) == (True, True)
    assert embedding_backfill.continue_backfill(result) is True
    assert _count(world, "SELECT count(*) FROM corpus_chunks WHERE embedding IS NOT NULL") == 2

    _age_serving(world)
    ticks = iter(range(100))
    assert emb.retire_old_vectors(seconds=3, clock=lambda: next(ticks)) is True
    assert state.retired() is None

    for _ in range(10):
        if not emb.retire_old_vectors():
            break

    assert state.retired() == "bge-m3"
    assert _count(world, "SELECT count(*) FROM corpus_chunks WHERE embedding IS NOT NULL") == 0
    assert _count(world, "SELECT count(*) FROM knowledge_repository_chunks WHERE embedding IS NOT NULL") == 1
    assert _count(world, "SELECT count(*) FROM knowledge_repository_chunk_vectors WHERE model = 'bge-small'") == 1
    with pytest.raises(ValueError):
        index.drop_retired_vectors(reader=RepositoryReader.owner("u1"), keep_model="bge-m3", limit=1)
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors WHERE model = 'bge-m3'") == 2
    assert embedding_backfill.backfill_missing_embeddings()["remaining"] is False


def test_an_aborted_transition_loses_its_partial_target_vectors_and_keeps_the_serving_ones(world, monkeypatch):
    from src.ingest import embedding_backfill

    _chunk(world, "ck1", SMALL)
    _chunk(world, "ck2", SMALL)
    _chunk(world, "ck3", None)
    chunks, state = _repos()
    chunks.set_missing_embeddings({"ck1": LARGE, "ck3": LARGE}, model="bge-m3")
    state.ensure("bge-small")
    _age_serving(world)
    state.mark_retired("bge-small")
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-small")
    monkeypatch.setattr(emb, "_retiring_sources", lambda: [chunks])
    monkeypatch.setattr(embedding_backfill, "embedding_source_available", lambda: True)
    emb.reset_serving_cache()

    assert emb.retire_old_vectors() is False
    assert state.retired() == "bge-small"
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors") == 2

    embedding_backfill.backfill_missing_embeddings(time_budget_seconds=0)
    assert state.retired() is None

    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-small")
    assert emb.retire_old_vectors() is False
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors") == 1
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors WHERE chunk_id = 'ck3'") == 1
    assert _count(world, "SELECT count(*) FROM corpus_chunks WHERE embedding IS NOT NULL") == 2
    assert state.retired() == "bge-small"


@pytest.fixture
def builtin_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(__spec__=object()))


class _BuiltinModel:
    def __init__(self, vector):
        self.vector = vector

    def encode(self, texts, **_kwargs):
        return [self.vector for _ in texts]


def _vectors(chunks, ids):
    found = chunks.list_embeddings_for_ids(collection_scope(["c1"]), ids)
    return {i: "builtin" if v[0] == pytest.approx(LARGE[0]) else "endpoint" for i, v in found.items()}


def test_an_endpoint_fills_beside_the_builtin_vectors_then_takes_over_and_rolls_back(
    world, embedding_endpoint, builtin_extra, monkeypatch
):
    from src.ingest import embedding_backfill
    from src.knowledge_packaging import corpus_fingerprint

    served, settings = embedding_endpoint
    served["dims"] = settings[("embeddings", "dimensions")] = 1024
    key = "BAAI/bge-m3#1024"
    monkeypatch.setattr(embedding_backfill, "FILL_WINDOW", 1)
    _chunk(world, "ck1", LARGE)
    _chunk(world, "ck2", None)
    chunks, state = _repos()
    state.ensure("bge-m3")
    state.set_search("builtin")

    monkeypatch.setattr(emb, "_model", _BuiltinModel(LARGE))
    monkeypatch.setattr(emb, "_model_name", emb.builtin_model_key())

    assert emb.search_vector_key() == "bge-m3"
    assert emb.embed_query("q") == emb.embed_texts(["a"])[0] == pytest.approx(LARGE)
    assert served["requests"] == []

    assert ops_export_repo().search_index_stats()["chunks_embedded_estimate"] == 0
    held = embedding_backfill.backfill_missing_embeddings()
    assert (held["embedded"], held["remaining"], state.search()) == (2, True, "builtin")
    assert ops_export_repo().search_index_stats()["chunks_embedded_estimate"] == 2
    assert _vectors(chunks, ["ck1", "ck2"]) == {"ck1": "builtin"}
    with world.connect() as conn:
        assert conn.execute(sa.text("SELECT chunk_id, model FROM corpus_chunk_vectors")).all() == [("ck1", key)]

    _chunk(world, "ck4", None)
    held_package = corpus_fingerprint("c1")
    switched = embedding_backfill.backfill_missing_embeddings()
    assert (switched["embedded"], switched["rest_seconds"]) == (1, embedding_backfill.CATCH_UP_SECONDS)
    assert state.search() == key
    assert corpus_fingerprint("c1") != held_package
    assert _vectors(chunks, ["ck1", "ck2"]) == {"ck1": "endpoint", "ck2": "endpoint"}
    asked = len(served["requests"])
    emb.embed_query("q")
    assert len(served["requests"]) == asked + 1
    assert emb.embed_texts(["a"], model_key=emb.builtin_model_key()) == [pytest.approx(LARGE)]
    assert len(served["requests"]) == asked + 1

    assert embedding_backfill.backfill_missing_embeddings()["remaining"] is True
    _age_serving(world)
    _chunk(world, "ck5", None)
    assert embedding_backfill.backfill_missing_embeddings()["remaining"] is True
    assert embedding_backfill.backfill_missing_embeddings()["remaining"] is False
    _chunk(world, "ck3", None)
    steady = embedding_backfill.backfill_missing_embeddings()
    assert (steady["embedded"], steady["remaining"]) == (1, False)

    settings[("embeddings", "model")] = "other/model"
    assert (emb.search_vector_key(), embedding_backfill.backfill_missing_embeddings()["embedded"]) == (key, 0)
    url = settings.pop(("embeddings", "url"))
    emb.search_vector_key()
    assert state.search() == key
    settings[("embeddings", "url")] = url

    del settings[("embeddings", "url")], settings[("embeddings", "model")]
    assert emb.search_vector_key() == "bge-m3"
    assert state.search() == "builtin"
    assert emb.embed_texts(["a"], model_key=key) is None
    assert _vectors(chunks, ["ck1", "ck2", "ck3"]) == {"ck1": "builtin"}

    monkeypatch.setattr(emb, "_model_name", "bge-m3")
    assert embedding_backfill.backfill_missing_embeddings()["embedded"] == 4
    assert _vectors(chunks, ["ck1", "ck2", "ck3"]) == dict.fromkeys(["ck1", "ck2", "ck3"], "builtin")
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors WHERE model LIKE '%%#1024'") == 1
    assert _count(world, "SELECT count(*) FROM corpus_chunks WHERE embedding_model = 'BAAI/bge-m3#1024'") == 4


@pytest.mark.parametrize(
    ("builtin", "stored", "dimensions", "extra", "held"),
    [
        ("bge-m3", [1024], 1024, True, False),
        ("bge-m3", ["tagged"], 1024, True, True),
        ("bge-small", [384], 8, True, True),
        ("bge-small", ["beside"], 8, True, True),
        ("bge-small", [384], 8, False, False),
        ("bge-small", [384, 8], 8, True, False),
        ("bge-small", [], 8, True, False),
        (None, [384], 8, True, False),
    ],
)
def test_an_endpoint_is_held_back_only_when_there_are_builtin_vectors_to_keep_serving(
    world, embedding_endpoint, monkeypatch, builtin, stored, dimensions, extra, held
):
    _, settings = embedding_endpoint
    module = SimpleNamespace(__spec__=object()) if extra else None
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    settings[("embeddings", "dimensions")] = dimensions
    for i, size in enumerate(stored):
        _chunk(world, f"ck{i}", LARGE if size == "tagged" else None if size == "beside" else [0.1] * size)
        if size == "tagged":
            with world.begin() as conn:
                conn.execute(
                    sa.text("UPDATE corpus_chunks SET embedding_model = 'BAAI/bge-m3' WHERE id = :id"), {"id": f"ck{i}"}
                )
        if size == "beside":
            with world.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO corpus_chunk_vectors (chunk_id, model, embedding) VALUES (:id, 'bge-small', :v)"
                    ),
                    {"id": f"ck{i}", "v": SMALL},
                )
    chunks, state = _repos()
    if builtin:
        state.ensure(builtin)

    key = f"BAAI/bge-m3#{dimensions}"
    assert emb.search_vector_key() == (builtin if held else key)
    assert state.search() == ("builtin" if held else key)
    if held:
        return

    ids = [f"ck{i}" for i in range(len(stored))]
    usable = {chunk_id for chunk_id, size in zip(ids, stored) if size == dimensions}
    assert set(chunks.list_embeddings_for_ids(collection_scope(["c1"]), ids)) == usable
    missing, _ = chunks.scan_missing_embeddings(after_id=None, window=10, model=key)
    assert {row["id"] for row in missing} == set(ids) - usable
    settings[("embeddings", "dimensions")] = 16
    assert emb.search_vector_key() == state.search() == "BAAI/bge-m3#16"


def test_clearing_the_endpoint_during_the_fill_gives_every_chunk_a_builtin_vector_again(
    world, embedding_endpoint, builtin_extra, monkeypatch
):
    from src.ingest import embedding_backfill

    _, settings = embedding_endpoint
    monkeypatch.setattr(embedding_backfill, "FILL_WINDOW", 1)
    _chunk(world, "ck1", SMALL)
    _chunk(world, "ck2", None)
    chunks, state = _repos()
    state.ensure("bge-small")
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-small")
    monkeypatch.setattr(embedding_backfill, "target_model_key", lambda: "bge-small")
    assert emb.search_vector_key() == "bge-small"
    assert embedding_backfill.backfill_missing_embeddings()["embedded"] == 2

    del settings[("embeddings", "url")], settings[("embeddings", "model")]
    monkeypatch.setattr(emb, "_model", _BuiltinModel(SMALL))
    monkeypatch.setattr(emb, "_model_name", "bge-small")

    assert embedding_backfill.backfill_missing_embeddings()["embedded"] == 1
    assert chunks.list_embeddings_for_ids(collection_scope(["c1"]), ["ck1", "ck2"]) == {
        "ck1": pytest.approx(SMALL),
        "ck2": pytest.approx(SMALL),
    }
    assert state.find_fill("BAAI/bge-m3#8") is None

    _age_serving(world)
    emb.retire_old_vectors()
    assert _count(world, "SELECT count(*) FROM corpus_chunk_vectors WHERE chunk_id = 'ck1'") == 1
    assert _count(world, "SELECT cardinality(embedding) FROM corpus_chunks WHERE id = 'ck2'") == 8


def test_vectors_computed_before_the_switch_are_not_stored_after_it(
    world, embedding_endpoint, builtin_extra, monkeypatch
):
    from src.ingest import runner

    _, settings = embedding_endpoint
    settings[("embeddings", "dimensions")] = 384
    _chunk(world, "ck1", SMALL)
    _, state = _repos()
    state.ensure("bge-small")
    state.set_search("builtin")

    class _SwitchingModel(_BuiltinModel):
        def encode(self, texts, **kwargs):
            state.set_search("BAAI/bge-m3#384")
            emb.reset_serving_cache()
            return super().encode(texts, **kwargs)

    monkeypatch.setattr(emb, "_model", _SwitchingModel(SMALL))
    monkeypatch.setattr(emb, "_model_name", emb.builtin_model_key())

    assert runner._chunk_embed_store("c1", "f1", "quarterly revenue report") == (1, False)
    assert _count(world, "SELECT count(embedding) FROM corpus_chunks") == 0


def test_a_fill_continues_from_its_saved_position(world, embedding_endpoint):
    from src.ingest import embedding_backfill

    served, _ = embedding_endpoint
    _chunk(world, "ck1", None, text="first")
    _chunk(world, "ck2", None, text="second")
    _, state = _repos()
    state.fill("BAAI/bge-m3#8")
    state.advance_fill("BAAI/bge-m3#8", "ck1", 1)

    assert embedding_backfill.backfill_missing_embeddings()["embedded"] == 1
    assert [r["input"] for r in served["requests"]] == [["second"]]
