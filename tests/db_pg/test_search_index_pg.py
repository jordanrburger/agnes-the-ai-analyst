from __future__ import annotations

import contextlib
import hashlib

import pytest

from src.repositories import search_index_repo
from src.search.index_scope import OwnerRefScope

KINDS = ("collection_chunk", "note_chunk", "artifact_section")


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine_at_head


def _doc(source_id, content, owner="", **extra):
    return {
        "source_id": source_id,
        "content": content,
        "owner_ref": owner,
        "content_hash": hashlib.sha256(content.encode()).hexdigest(),
        **extra,
    }


def test_a_changed_document_loses_its_vectors_and_an_unchanged_one_keeps_them(pg_app):
    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("a", "alpha text"), _doc("b", "beta text")])
    repo.set_vectors("bge-m3", [(ids["a"], [1.0, 0.0]), (ids["b"], [0.0, 1.0])])

    other = repo.upsert_documents("collection_chunk", [_doc("a", "alpha text")])
    repo.set_vectors("bge-m3", [(other["a"], [1.0, 0.0])])

    again = repo.upsert_documents("note_chunk", [_doc("a", "alpha text"), _doc("b", "beta changed")])

    assert again == ids
    assert repo.known_hashes("note_chunk", ["a", "b", "c"]) == {
        "a": hashlib.sha256(b"alpha text").hexdigest(),
        "b": hashlib.sha256(b"beta changed").hexdigest(),
    }
    assert repo.documents_missing("bge-m3", 10) == [
        (ids["b"], "beta changed", hashlib.sha256(b"beta changed").hexdigest())
    ]
    assert repo.has_missing_embeddings("bge-m3") is True
    repo.set_vectors("bge-m3", [(ids["b"], [0.0, 1.0])])
    assert repo.has_missing_embeddings("bge-m3") is False

    repo.upsert_documents("note_chunk", [_doc("a", "alpha rewritten")])
    assert repo.known_hashes("collection_chunk", ["a"]) == {"a": hashlib.sha256(b"alpha text").hexdigest()}
    assert repo.has_missing_embeddings("bge-m3") is True
    assert [row[:2] for row in repo.documents_missing("bge-m3", 10)] == [(ids["a"], "alpha rewritten")]
    assert repo.delete_documents("note_chunk", ["a"]) == 1
    assert repo.known_hashes("collection_chunk", ["a"]) != {}
    assert len(repo.vector_candidates("bge-m3", [1.0, 0.0], OwnerRefScope({"collection_chunk": None}), 5)) == 1


def test_kind_reads_stay_inside_their_kind_model_and_ids(pg_app):
    repo = search_index_repo()
    gaps = repo.upsert_documents("memory_source_gap", [_doc("g1", "gap one"), _doc("g2", "gap two")])
    notes = repo.upsert_documents("note_chunk", [_doc("g1", "a note"), _doc("n2", "another note")])
    repo.set_vectors("bge-m3", [(gaps["g1"], [1.0, 0.0]), (notes["g1"], [0.0, 1.0])])
    repo.set_vectors("bge-small", [(gaps["g2"], [0.5, 0.5])])

    assert repo.kind_hashes("memory_source_gap") == {
        "g1": hashlib.sha256(b"gap one").hexdigest(),
        "g2": hashlib.sha256(b"gap two").hexdigest(),
    }
    assert [row[0] for row in repo.documents_missing("bge-m3", 10, kinds=["memory_source_gap"])] == [gaps["g2"]]
    assert [row[0] for row in repo.documents_missing("bge-m3", 10)] == [gaps["g2"], notes["n2"]]
    assert repo.kind_vectors("bge-m3", "memory_source_gap", ["g1", "g2", "n2"]) == {"g1": [1.0, 0.0]}
    assert repo.kind_vectors("bge-small", "memory_source_gap", ["g1", "g2"]) == {"g2": [0.5, 0.5]}
    assert repo.kind_vectors("bge-m3", "memory_source_gap", []) == {}


def test_models_are_rows_and_a_deleted_document_takes_its_vectors(pg_app):
    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("a", "alpha"), _doc("b", "beta")])
    repo.set_vectors("bge-small", [(ids["a"], [1.0]), (ids["b"], [1.0])])
    repo.set_vectors("bge-m3", [(ids["a"], [1.0, 0.0])])

    assert repo.stored_models() == {"bge-small", "bge-m3"}
    assert repo.has_missing_embeddings("bge-m3") is True
    assert repo.delete_other_models(["bge-m3"]) == 2
    assert repo.stored_models() == {"bge-m3"}
    assert repo.delete_documents("note_chunk", ["a"]) == 1
    assert repo.stored_models() == set()


@pytest.fixture
def two_owners(pg_app):
    repo = search_index_repo()
    for kind in KINDS:
        for owner, vec in (("owner-a", [1.0, 0.0]), ("owner-b", [0.9, 0.1])):
            ids = repo.upsert_documents(kind, [_doc(f"{kind}-{owner}", f"shared budget words {kind} {owner}", owner)])
            repo.set_vectors("bge-m3", [(ids[f"{kind}-{owner}"], vec)])
    return repo


def _owners(rows):
    return sorted(row["owner_ref"] for row in rows)


@pytest.mark.parametrize("path", ["word", "vector"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_reader_never_sees_another_owners_document_of_any_kind(two_owners, kind, path):
    def read(scope, **kw):
        if path == "word":
            return two_owners.word_candidates("budget", scope, 50, **kw)
        return two_owners.vector_candidates("bge-m3", [1.0, 0.0], scope, 50, **kw)

    only_a = OwnerRefScope({k: frozenset({"owner-a"}) for k in KINDS})
    assert _owners(read(only_a)) == ["owner-a"] * len(KINDS)
    assert _owners(read(only_a, kinds=[kind])) == ["owner-a"]

    one_kind = OwnerRefScope({kind: frozenset({"owner-b"})})
    rows = read(one_kind)
    assert [(r["kind"], r["owner_ref"]) for r in rows] == [(kind, "owner-b")]

    everything_of_kind = OwnerRefScope({kind: None})
    assert sorted(r["kind"] for r in read(everything_of_kind)) == [kind] * 2


@pytest.mark.parametrize("path", ["word", "vector"])
@pytest.mark.parametrize(
    "refs", [{}, {"note_chunk": frozenset()}, {"note_chunk": frozenset(), "artifact_section": frozenset()}]
)
def test_a_reader_that_reaches_nothing_gets_nothing(two_owners, refs, path):
    scope = OwnerRefScope(refs)

    assert scope.reaches_nothing is True
    if path == "word":
        assert two_owners.word_candidates("budget", scope, 50) == []
    else:
        assert two_owners.vector_candidates("bge-m3", [1.0, 0.0], scope, 50) == []


def test_vector_candidates_are_ranked_by_cosine_for_the_model_asked(two_owners):
    everyone = OwnerRefScope({"note_chunk": None})

    rows = two_owners.vector_candidates("bge-m3", [1.0, 0.0], everyone, 5)

    assert [r["owner_ref"] for r in rows] == ["owner-a", "owner-b"]
    assert rows[0]["score"] > rows[1]["score"]
    assert two_owners.vector_candidates("bge-small", [1.0, 0.0], everyone, 5) == []


def test_a_scope_with_nothing_readable_selects_no_rows_in_sql(two_owners, pg_app):
    import sqlalchemy as sa

    readable = OwnerRefScope({}).readable_documents("d")

    with pg_app.connect() as conn:
        assert conn.execute(sa.text(f"SELECT count(*) FROM {readable.text}"), readable.params).scalar() == 0


@pytest.mark.parametrize("path", ["word", "vector"])
def test_an_empty_kind_next_to_a_readable_one_stays_empty(two_owners, path):
    scope = OwnerRefScope({"note_chunk": frozenset(), "artifact_section": frozenset({"owner-a"})})

    assert scope.reaches_nothing is False
    if path == "word":
        rows = two_owners.word_candidates("budget", scope, 50)
    else:
        rows = two_owners.vector_candidates("bge-m3", [1.0, 0.0], scope, 50)
    assert [(r["kind"], r["owner_ref"]) for r in rows] == [("artifact_section", "owner-a")]


def test_an_upsert_moves_the_owner_keeps_metadata_and_the_last_duplicate_wins(pg_app):
    repo = search_index_repo()
    repo.upsert_documents("note_chunk", [_doc("a", "budget plan", "owner-a", metadata={"path": "x.md"})])

    repo.upsert_documents(
        "note_chunk",
        [_doc("a", "budget plan", "owner-b", metadata={"path": "y.md"}), _doc("a", "budget plan", "owner-c")],
    )

    only_b = OwnerRefScope({"note_chunk": frozenset({"owner-b"})})
    only_c = OwnerRefScope({"note_chunk": frozenset({"owner-c"})})
    assert repo.word_candidates("budget", only_b, 5) == []
    rows = repo.word_candidates("budget", only_c, 5)
    assert [r["owner_ref"] for r in rows] == ["owner-c"]
    repo.upsert_documents("note_chunk", [_doc("a", "budget plan", "owner-c", metadata={"path": "z.md"})])
    assert repo.word_candidates("budget", only_c, 5)[0]["metadata"] == {"path": "z.md"}


def test_a_blank_query_and_the_limit_hold(two_owners):
    everyone = OwnerRefScope({k: None for k in KINDS})

    assert two_owners.word_candidates("   ", everyone, 5) == []
    assert len(two_owners.word_candidates("budget", everyone, 2)) == 2
    assert len(two_owners.vector_candidates("bge-m3", [1.0, 0.0], everyone, 2)) == 2


def test_a_late_vector_for_replaced_content_is_not_stored(pg_app):
    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("a", "first text")])
    (doc_id, _, seen_hash) = repo.documents_missing("bge-m3", 5)[0]
    repo.upsert_documents("note_chunk", [_doc("a", "second text")])

    assert repo.set_vectors("bge-m3", [(doc_id, [1.0, 0.0])], {doc_id: seen_hash}) == 0
    assert repo.stored_models() == set()
    assert repo.has_missing_embeddings("bge-m3") is True

    (_, _, fresh_hash) = repo.documents_missing("bge-m3", 5)[0]
    assert repo.set_vectors("bge-m3", [(ids["a"], [1.0, 0.0])], {ids["a"]: fresh_hash}) == 1
    assert repo.has_missing_embeddings("bge-m3") is False


@pytest.fixture
def pgvector(pg_app):
    import sqlalchemy as sa

    with pg_app.connect() as conn:
        if not conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first():
            pytest.skip("pgvector is not installed on the test Postgres server")
    return pg_app


def _spread(repo, per_kind=60, dims=8):
    import random

    rng = random.Random(7)
    for kind in KINDS:
        for owner in ("owner-a", "owner-b"):
            rows = [_doc(f"{kind}-{owner}-{i}", f"{kind} {owner} text {i}", owner) for i in range(per_kind)]
            ids = repo.upsert_documents(kind, rows)
            repo.set_vectors("bge-m3", [(ids[r["source_id"]], [rng.uniform(-1, 1) for _ in range(dims)]) for r in rows])


def test_an_indexed_search_ranks_like_the_exact_scan_and_never_leaves_the_readers_scope(pgvector):
    repo = search_index_repo()
    _spread(repo, per_kind=1500)
    only_a = OwnerRefScope({k: frozenset({"owner-a"}) for k in KINDS})
    one_kind = OwnerRefScope({"note_chunk": None, "artifact_section": frozenset({"owner-b"})})
    queries = [[1.0] + [0.0] * 7, [0.2, -0.4, 0.6, 0.1, -0.3, 0.5, 0.0, -0.1]]
    cases = [(only_a, None), (only_a, ["note_chunk"]), (one_kind, None)]
    exact = {
        (i, j): repo.vector_candidates("bge-m3", q, s, 5, kinds=k)
        for i, q in enumerate(queries)
        for j, (s, k) in enumerate(cases)
    }
    assert repo.vector_index_dimensions("bge-m3") is None

    assert repo.ensure_vector_index("bge-m3") is True

    assert repo.vector_index_dimensions("bge-m3") == 8
    for i, q in enumerate(queries):
        for j, (scope, kinds) in enumerate(cases):
            rows = repo.vector_candidates("bge-m3", q, scope, 5, kinds=kinds)
            assert [r["id"] for r in rows] == [r["id"] for r in exact[(i, j)]]
            assert [round(r["score"], 2) for r in rows] == [round(r["score"], 2) for r in exact[(i, j)]]
    assert {r["owner_ref"] for r in repo.vector_candidates("bge-m3", queries[0], only_a, 50)} == {"owner-a"}


def test_the_query_the_search_runs_is_served_by_the_index(pgvector):
    import sqlalchemy as sa

    repo = search_index_repo()
    _spread(repo, per_kind=1500)
    assert repo.ensure_vector_index("bge-m3") is True
    scope = OwnerRefScope({k: frozenset({"owner-a"}) for k in KINDS})
    stmt, params = repo._indexed_statement("bge-m3", 8, scope.readable_documents("d"), 5, None, [1.0] + [0.0] * 7)

    with pgvector.begin() as conn:
        conn.execute(sa.text("ANALYZE search_vectors"))
        conn.execute(sa.text("ANALYZE search_documents"))
        plan = "\n".join(conn.execute(sa.text("EXPLAIN " + stmt.text), params).scalars())

    assert "ix_search_vectors_hnsw_" in plan, plan


@contextlib.contextmanager
def _database_settings(engine, repo, *settings):
    import sqlalchemy as sa

    from src.sql_ident import quote_ident

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        database = quote_ident(conn.execute(sa.text("SELECT current_database()")).scalar())
        for setting in settings:
            conn.execute(sa.text(f"ALTER DATABASE {database} SET {setting}"))
    repo._engine.dispose()
    try:
        yield
    finally:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for setting in settings:
                conn.execute(sa.text(f"ALTER DATABASE {database} RESET {setting.split(' ')[0]}"))
        repo._engine.dispose()


def test_an_index_scan_that_comes_back_short_is_completed_by_the_exact_scan_without_losing_its_own_hits(pgvector):
    repo = search_index_repo()
    vectors = [[0.0, 1.0], [0.1, 1.0], [0.2, 1.0], [1.0, 0.0]]
    ids = repo.upsert_documents("note_chunk", [_doc(f"d{i}", f"text {i}", "owner-a") for i in range(4)])
    repo.set_vectors("bge-m3", [(ids[f"d{i}"], v) for i, v in enumerate(vectors)])
    assert repo.ensure_vector_index("bge-m3") is True
    scope = OwnerRefScope({"note_chunk": frozenset({"owner-a"})})

    rows = repo.vector_candidates("bge-m3", [1.0, 0.0], scope, 5, scan_cap=2)

    assert [r["source_id"] for r in rows] == ["d3", "d2", "d1", "d0"]


def test_a_short_index_scan_never_replaces_the_exact_scores_with_its_half_precision_ones(pgvector):
    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("d0", "text 0", "owner-a"), _doc("d1", "text 1", "owner-a")])
    repo.set_vectors("bge-m3", [(ids["d0"], [1.0, 1.0004]), (ids["d1"], [1.0, 1.0002])])
    assert repo.ensure_vector_index("bge-m3") is True
    scope = OwnerRefScope({"note_chunk": frozenset({"owner-a"})})

    rows = repo.vector_candidates("bge-m3", [1.0, 0.0], scope, 3)

    assert [r["source_id"] for r in rows] == ["d1", "d0"]
    assert rows[0]["score"] > rows[1]["score"]


def test_a_retired_model_takes_its_index_and_an_odd_model_name_never_reaches_sql(pgvector):
    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("a", "alpha")])
    repo.set_vectors("bge-m3", [(ids["a"], [1.0, 0.0])])
    repo.set_vectors("bge-small", [(ids["a"], [1.0, 0.0, 0.5])])
    assert repo.ensure_vector_index("bge-small") is True
    assert repo.ensure_vector_index("bge-m3'; DROP TABLE search_vectors; --") is False
    assert repo.ensure_vector_indexes(min_rows=0) == ["bge-m3", "bge-small"]

    repo.delete_other_models(["bge-m3"])

    assert repo.vector_index_dimensions("bge-small") is None
    assert repo.vector_index_dimensions("bge-m3") == 2
    assert repo.ensure_vector_indexes(min_rows=5) == []


def test_a_failing_index_cleanup_leaves_the_committed_removal_reported(pgvector):
    import sqlalchemy as sa

    repo = search_index_repo()
    ids = repo.upsert_documents("note_chunk", [_doc("a", "alpha")])
    repo.set_vectors("bge-m3", [(ids["a"], [1.0, 0.0])])
    repo.set_vectors("bge-small", [(ids["a"], [1.0, 0.0, 0.5])])
    assert repo.ensure_vector_index("bge-small") is True

    with _database_settings(pgvector, repo, "lock_timeout = '300ms'"):
        with pgvector.connect() as holder:
            tx = holder.begin()
            holder.execute(sa.text("LOCK TABLE search_vectors IN SHARE UPDATE EXCLUSIVE MODE"))
            try:
                assert repo.delete_other_models(["bge-m3"]) == 1
            finally:
                tx.rollback()

    assert repo.stored_models() == {"bge-m3"}
    assert repo.vector_index_dimensions("bge-small") == 3
