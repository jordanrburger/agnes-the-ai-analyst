from __future__ import annotations

import os
import sys
import types
from importlib.machinery import ModuleSpec

import pytest
import sqlalchemy as sa

from src.artifacts.search_models import builtin_config_for
from src.ingest.embeddings import embedding_dimension
from src.repositories import corpus_chunks_repo
from src.search import collection_mirror
from tests.helpers.read_scope import collection_scope

pytestmark = [pytest.mark.pg_only, pytest.mark.usefixtures("search_index_mirror_on")]


def _embedding_package(monkeypatch, installed):
    module = None
    if installed:
        module = types.ModuleType("sentence_transformers")
        module.__spec__ = ModuleSpec("sentence_transformers", loader=None)
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    _embedding_package(monkeypatch, installed=True)
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    with pg_engine_at_head.begin() as conn:
        for corpus in ("col_a", "col_b"):
            conn.execute(
                sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:i, :i, :i, 'u')"),
                {"i": corpus},
            )
        for file_id, corpus in (("cf_1", "col_a"), ("cf_2", "col_a")):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_files (id, corpus_id, filename, sha256, file_type) "
                    "VALUES (:f, :c, :f, :f, 'txt')"
                ),
                {"f": file_id, "c": corpus},
            )
    return pg_engine_at_head


def _chunk(file_id, ordinal, text, corpus="col_a", **extra):
    return {"corpus_id": corpus, "file_id": file_id, "ordinal": ordinal, "text": text, **extra}


def _docs(engine):
    with engine.connect() as conn:
        return {
            r.source_id: r
            for r in conn.execute(
                sa.text("SELECT source_id, owner_ref, content, metadata FROM search_documents WHERE kind = :k"),
                {"k": collection_mirror.KIND},
            )
        }


def _vectors(engine):
    with engine.connect() as conn:
        return sorted(
            (r.source_id, r.model)
            for r in conn.execute(
                sa.text(
                    "SELECT d.source_id, v.model FROM search_vectors v JOIN search_documents d ON d.id = v.doc_id "
                    "WHERE d.kind = :k"
                ),
                {"k": collection_mirror.KIND},
            )
        )


def _ids(engine, file_id):
    with engine.connect() as conn:
        return list(
            conn.execute(
                sa.text("SELECT id FROM corpus_chunks WHERE file_id = :f ORDER BY ordinal"), {"f": file_id}
            ).scalars()
        )


def _small():
    return builtin_config_for("bge-small").fingerprint


def _large():
    return builtin_config_for("bge-m3").fingerprint


def test_a_new_chunk_is_mirrored_with_its_owner_metadata_and_the_vector_it_came_with(pg_app):
    repo = corpus_chunks_repo()
    vector = [0.1] * embedding_dimension()

    repo.add_many(
        [
            _chunk("cf_1", 0, "alpha text", embedding=vector, section_path="A > B", page=3),
            _chunk("cf_1", 1, "beta text"),
            _chunk("cf_1", 2, ""),
        ]
    )

    first, second, empty = _ids(pg_app, "cf_1")
    docs = _docs(pg_app)
    assert sorted(docs) == sorted([first, second, empty])
    assert docs[empty].content == ""
    assert docs[first].owner_ref == "col_a"
    assert docs[first].content == "alpha text"
    assert docs[first].metadata == {
        "file_id": "cf_1",
        "ordinal": 0,
        "section_path": "A > B",
        "page": 3,
        "bbox": None,
        "chunk_metadata": None,
    }
    assert _vectors(pg_app) == [(first, _small())]


def test_a_file_that_goes_takes_its_documents_and_only_its_own(pg_app):
    repo = corpus_chunks_repo()
    repo.add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_2", 0, "gamma text")])
    keep = _ids(pg_app, "cf_2")

    repo.delete_for_file("cf_1")

    assert sorted(_docs(pg_app)) == keep


def test_a_file_moved_to_another_collection_moves_its_documents_and_a_stale_expectation_moves_nothing(pg_app):
    repo = corpus_chunks_repo()
    repo.add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_2", 0, "gamma text")])

    assert repo.reassign_file_corpus("cf_1", "col_b", expected_corpus_id="col_x") == 0
    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_a"}
    assert repo.reassign_file_corpus("cf_1", "col_b", expected_corpus_id="col_a") == 1

    owners = {d.content: d.owner_ref for d in _docs(pg_app).values()}
    assert owners == {"alpha text": "col_b", "gamma text": "col_a"}


def test_a_merged_collection_moves_every_document_of_its_sources(pg_app):
    corpus_chunks_repo().add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_2", 0, "gamma text", corpus="col_b")])

    with pg_app.begin() as conn:
        collection_mirror.move_corpora(conn, ["col_a", "col_b"], "col_c")

    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_c"}


def test_a_merge_of_collections_through_the_consolidation_moves_the_documents(pg_app):
    from src.repositories import sharepoint_collection_consolidation_repo

    corpus_chunks_repo().add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_2", 0, "gamma text")])

    sharepoint_collection_consolidation_repo().consolidate(source_ids=["col_a"], target_id="col_b")

    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_b"}


def _endpoint_settings(tmp_path, monkeypatch, dimensions):
    from app import instance_config

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(
        "features:\n  search_index_mirror: true\n"
        "search:\n  embeddings:\n    url: https://models.example.com/v1/embeddings\n"
        f"    model: vendor/model-x\n    dimensions: {dimensions}\n"
    )
    monkeypatch.setenv("STATE_DIR", str(state))
    getattr(instance_config, "reset_cache", lambda: None)()
    return f"vendor/model-x|{dimensions}|"


def test_vectors_of_an_endpoint_model_carry_its_fingerprint_through_the_write_hook_and_a_retired_one_goes(
    pg_app, tmp_path, monkeypatch
):
    fingerprint = _endpoint_settings(tmp_path, monkeypatch, 7)
    repo = corpus_chunks_repo()

    repo.add_many([_chunk("cf_1", 0, "endpoint text", embedding=[0.5] * 7)])

    (only,) = _ids(pg_app, "cf_1")
    assert _vectors(pg_app) == [(only, fingerprint)]
    with pg_app.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT id, 'vendor/old-model|9|', ARRAY[0.5]::real[] FROM search_documents WHERE source_id = :s"
            ),
            {"s": only},
        )
        collection_mirror.sync_chunks(conn, [only])
    assert _vectors(pg_app) == [(only, fingerprint)]


def test_vectors_follow_the_chunk_for_the_serving_model_the_target_model_and_a_retirement(pg_app):
    repo = corpus_chunks_repo()
    repo.add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_1", 1, "beta text")])
    first, second = _ids(pg_app, "cf_1")

    assert repo.set_missing_embeddings({first: [0.2] * embedding_dimension()}) == 1
    assert repo.set_missing_embeddings({first: [0.3] * 1024, second: [0.3] * 1024}, model="bge-m3") == 2
    assert _vectors(pg_app) == sorted([(first, _small()), (first, _large()), (second, _large())])

    assert repo.drop_retired_vectors("bge-small", 10) == 1
    assert _vectors(pg_app) == sorted([(first, _small()), (second, _large())])

    with pg_app.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_chunks SET embedding = NULL WHERE id = :i"), {"i": first})
        collection_mirror.sync_chunk_vectors(conn, [first])
    assert _vectors(pg_app) == [(second, _large())]


def test_a_mirror_that_cannot_be_written_never_blocks_the_collection(pg_app):
    repo = corpus_chunks_repo()
    with pg_app.begin() as conn:
        conn.execute(sa.text("ALTER TABLE search_documents RENAME TO search_documents_away"))
    try:
        assert repo.add_many([_chunk("cf_1", 0, "alpha text")]) == 1
        repo.delete_for_file("cf_1")
        assert _ids(pg_app, "cf_1") == []
        assert repo.add_many([_chunk("cf_1", 0, "alpha again")]) == 1
    finally:
        with pg_app.begin() as conn:
            conn.execute(sa.text("ALTER TABLE search_documents_away RENAME TO search_documents"))
    assert len(_ids(pg_app, "cf_1")) == 1
    assert _docs(pg_app) == {}


def test_a_sync_leaves_the_vectors_the_chunk_still_holds_untouched(pg_app):
    repo = corpus_chunks_repo()
    repo.add_many([_chunk("cf_1", 0, "alpha text", embedding=[0.1] * embedding_dimension())])
    (chunk,) = _ids(pg_app, "cf_1")

    def written():
        with pg_app.connect() as conn:
            return conn.execute(
                sa.text("SELECT xmin::text FROM search_vectors WHERE model = :m"), {"m": _small()}
            ).scalar()

    before = written()
    assert repo.set_missing_embeddings({chunk: [0.3] * 1024}, model="bge-m3") == 1

    assert written() == before
    assert _vectors(pg_app) == sorted([(chunk, _small()), (chunk, _large())])


def test_an_instance_with_no_embedding_model_still_mirrors_the_text(pg_app, monkeypatch):
    _embedding_package(monkeypatch, installed=False)
    repo = corpus_chunks_repo()

    repo.add_many([_chunk("cf_1", 0, "words only")])

    assert [d.content for d in _docs(pg_app).values()] == ["words only"]
    assert _vectors(pg_app) == []


def test_a_removal_still_reaches_the_index_while_the_switch_is_off(pg_app):
    repo = corpus_chunks_repo()
    repo.add_many([_chunk("cf_1", 0, "alpha text"), _chunk("cf_2", 0, "gamma text")])
    assert len(_docs(pg_app)) == 2

    from app import instance_config
    from app.secrets import _state_dir

    (_state_dir() / "instance.yaml").write_text("features:\n  search_index_mirror: false\n")
    instance_config.reset_cache()
    repo.add_many([_chunk("cf_1", 1, "not copied while off")])
    assert len(_docs(pg_app)) == 2

    repo.delete_for_file("cf_1")
    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_a"}
    assert len(_docs(pg_app)) == 1

    assert repo.reassign_file_corpus("cf_2", "col_b", expected_corpus_id="col_a") == 1
    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_b"}

    from src.repositories import sharepoint_collection_consolidation_repo

    sharepoint_collection_consolidation_repo().consolidate(source_ids=["col_b"], target_id="col_a")
    assert {d.owner_ref for d in _docs(pg_app).values()} == {"col_a"}


def _read_index(on):
    from pathlib import Path

    import yaml

    from app.instance_config import reset_cache

    path = Path(os.environ["STATE_DIR"]) / "instance.yaml"
    config = yaml.safe_load(path.read_text())
    config["features"][collection_mirror.SWITCH] = on
    path.write_text(yaml.safe_dump(config))
    reset_cache()


def test_search_from_the_one_index_finds_what_the_chunk_table_finds_and_only_a_matching_copy(pg_app):
    repo = corpus_chunks_repo()
    vector = [0.1] * embedding_dimension()
    repo.add_many(
        [
            _chunk("cf_1", 0, "alpha budget plan", embedding=vector),
            _chunk("cf_1", 1, "beta budget review"),
            _chunk("cf_2", 0, "gamma budget notes", corpus="col_b"),
        ]
    )
    first, second = _ids(pg_app, "cf_1")
    scope = collection_scope(["col_a"])

    def found(query, limit=10):
        return [row["id"] for row in repo.search_candidates(scope, query, limit=limit)]

    chunk_table = (sorted(found("budget")), sorted(found("alpha beta")))
    assert chunk_table == (sorted([first, second]), sorted([first, second]))

    _read_index(True)
    assert (sorted(found("budget")), sorted(found("alpha beta"))) == chunk_table
    assert repo.list_embeddings_for_ids(scope, [first, second]) == {first: pytest.approx(vector)}

    with pg_app.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_chunks SET embedding = NULL WHERE id = :i"), {"i": first})
    assert repo.list_embeddings_for_ids(scope, [first]) == {first: pytest.approx(vector)}
    _read_index(False)
    assert repo.list_embeddings_for_ids(scope, [first]) == {}

    with pg_app.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_chunks SET text = 'alpha rewritten' WHERE id = :i"), {"i": first})
    _read_index(True)
    assert found("rewritten") == []
    assert found("alpha") == []
    assert found("rewritten budget") == [second]
    _read_index(False)
    assert found("rewritten") == [first]
    assert sorted(found("rewritten budget")) == sorted([first, second])
