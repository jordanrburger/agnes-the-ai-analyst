from __future__ import annotations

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
