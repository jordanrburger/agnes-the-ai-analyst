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

    again = repo.upsert_documents("note_chunk", [_doc("a", "alpha text"), _doc("b", "beta changed")])

    assert again == ids
    assert repo.known_hashes("note_chunk", ["a", "b", "c"]) == {
        "a": hashlib.sha256(b"alpha text").hexdigest(),
        "b": hashlib.sha256(b"beta changed").hexdigest(),
    }
    assert repo.documents_missing("bge-m3", 10) == [(ids["b"], "beta changed")]
    assert repo.has_missing_embeddings("bge-m3") is True
    repo.set_vectors("bge-m3", [(ids["b"], [0.0, 1.0])])
    assert repo.has_missing_embeddings("bge-m3") is False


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
