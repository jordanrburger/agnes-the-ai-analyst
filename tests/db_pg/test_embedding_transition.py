from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.ingest import embeddings as emb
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
    emb.reset_serving_cache()
    yield pg_engine_at_head
    emb.reset_serving_cache()


def _chunk(engine, chunk_id, vector):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text, embedding) "
                "VALUES (:id, 'c1', 'f1', 0, 'some text', :v)"
            ),
            {"id": chunk_id, "v": vector},
        )


def _repos():
    from src.repositories import corpus_chunks_repo, embedding_serving_repo

    return corpus_chunks_repo(), embedding_serving_repo()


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


def test_the_transition_is_off_until_every_source_can_hold_two_models(pg_engine_at_head, monkeypatch):
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-m3")

    assert emb.transition_enabled() is False
    assert emb.serving_model_key() == "bge-m3"
    assert emb.vector_model_key() is None
