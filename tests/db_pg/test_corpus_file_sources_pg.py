"""Postgres-only tests for the ``corpus_file_sources`` repository.

There is no DuckDB half to parametrize against (PG-first ratchet, A3) — see
``docs/migrations.md`` -> "Adding a PG-only feature". Pattern follows
``tests/db_pg/test_corpus_files_contract.py``'s PG construction helper.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_ID = "col_test"


def _make_repo(pg_engine_at_head, monkeypatch):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": CORPUS_ID, "slug": "test", "name": "Test", "by": "u"},
        )

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.corpus_files_pg import CorpusFilesPgRepository
    from src.repositories.corpus_file_sources_pg import CorpusFileSourcesPgRepository

    return (
        CorpusFileSourcesPgRepository(db_pg.get_engine()),
        CorpusFilesPgRepository(db_pg.get_engine()),
    )


def _add_file(cf_repo, *, sha256="s1", path=None):
    return cf_repo.add(
        corpus_id=CORPUS_ID,
        filename="a.md",
        sha256=sha256,
        file_type="md",
        size_bytes=10,
        storage_path="/blobs/a.md",
        path=path,
    )


def test_resolve_returns_none_when_unmapped(pg_engine_at_head, monkeypatch):
    repo, _cf = _make_repo(pg_engine_at_head, monkeypatch)
    assert repo.resolve(CORPUS_ID, "graph:missing") is None


def test_upsert_then_resolve_round_trips(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="doc1",
        source_sha256="sha1",
    )
    assert repo.resolve(CORPUS_ID, "graph:abc123") == file_id


def test_upsert_is_scoped_per_corpus(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(corpus_file_id=file_id, corpus_id=CORPUS_ID, source_stable_id="graph:abc123")
    assert repo.resolve("col_other", "graph:abc123") is None


def test_get_returns_full_row(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="doc1",
        source_sha256="sha1",
        source_url="https://example.com/doc",
    )
    row = repo.get(file_id)
    assert row is not None
    assert row["corpus_id"] == CORPUS_ID
    assert row["source_stable_id"] == "graph:abc123"
    assert row["source_doc_id"] == "doc1"
    assert row["source_sha256"] == "sha1"
    assert row["source_url"] == "https://example.com/doc"


def test_get_returns_none_when_missing(pg_engine_at_head, monkeypatch):
    repo, _cf = _make_repo(pg_engine_at_head, monkeypatch)
    assert repo.get("cf_nonexistent") is None


def test_upsert_refreshes_existing_mapping_same_corpus_file_id(pg_engine_at_head, monkeypatch):
    """Second upsert on the same corpus_file_id updates in place (doc_id
    rewritten when a provisional id is replaced — spec §6)."""
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="provisional",
    )
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="real-doc-id",
        source_sha256="sha-final",
    )
    row = repo.get(file_id)
    assert row["source_doc_id"] == "real-doc-id"
    assert row["source_sha256"] == "sha-final"
    # Still only one mapping row for this file.
    assert repo.resolve(CORPUS_ID, "graph:abc123") == file_id


def test_upsert_omitting_optional_fields_preserves_them(pg_engine_at_head, monkeypatch):
    """`source_doc_ids`/`source_sha256s` are independently optional on the
    upload endpoint, so a rename-only re-sync carries `source_stable_ids` and
    nothing else. Writing EXCLUDED unconditionally reset a real
    `source_doc_id` back to NULL — breaking the very lookup its index exists
    for (`facts` ingest resolves a doc_id through this column). Omitted now
    means "leave alone"; the wire format has no way to say "clear it"
    (Devin Review on #1655)."""
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="real-doc-id",
        source_sha256="crawler-sha",
    )

    # A rename-only delta: stable id only.
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
    )

    row = repo.get(file_id)
    assert row["source_doc_id"] == "real-doc-id", "an omitted doc_id must not null a stored one"
    assert row["source_sha256"] == "crawler-sha"

    # ...while a supplied value still overwrites (the provisional -> real
    # rewrite of spec §6 must keep working).
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="newer-doc-id",
    )
    assert repo.get(file_id)["source_doc_id"] == "newer-doc-id"


def test_unique_constraint_rejects_second_file_same_stable_id(pg_engine_at_head, monkeypatch):
    """(corpus_id, source_stable_id) is unique — a distinct corpus_file_id
    cannot claim a stable id another row already anchors."""
    import pytest

    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    first = _add_file(cf_repo, sha256="s1")
    second = _add_file(cf_repo, sha256="s2")
    repo.upsert(corpus_file_id=first, corpus_id=CORPUS_ID, source_stable_id="graph:dup")
    with pytest.raises(sa.exc.IntegrityError):
        repo.upsert(corpus_file_id=second, corpus_id=CORPUS_ID, source_stable_id="graph:dup")


def test_get_by_source_doc_id_returns_none_when_unmapped(pg_engine_at_head, monkeypatch):
    repo, _cf = _make_repo(pg_engine_at_head, monkeypatch)
    assert repo.get_by_source_doc_id("6a8e0bc93c07c56a") is None


def test_get_by_source_doc_id_round_trips(pg_engine_at_head, monkeypatch):
    """The lookup the file-source card's "Last run" drawer uses to resolve
    a rejection's sha16 `doc_id` to the file it belongs to — global (not
    scoped by corpus_id), unlike `resolve()`."""
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="6a8e0bc93c07c56a",
    )
    row = repo.get_by_source_doc_id("6a8e0bc93c07c56a")
    assert row is not None
    assert row["corpus_file_id"] == file_id
    assert row["corpus_id"] == CORPUS_ID


def test_resolve_doc_labels_empty_ids_returns_empty_dict(pg_engine_at_head, monkeypatch):
    repo, _cf = _make_repo(pg_engine_at_head, monkeypatch)
    assert repo.resolve_doc_labels([]) == {}


def test_resolve_doc_labels_batches_the_same_answer_as_get_by_source_doc_id(pg_engine_at_head, monkeypatch):
    """The batched sibling of ``get_by_source_doc_id`` + a corpus_files/
    file_corpora lookup per id — same shape, one round trip for every id."""
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo, sha256="s1")
    repo.upsert(
        corpus_file_id=file_id,
        corpus_id=CORPUS_ID,
        source_stable_id="graph:abc123",
        source_doc_id="doc-a",
    )
    labels = repo.resolve_doc_labels(["doc-a", "doc-unmapped"])
    assert labels["doc-a"] == {"name": "a.md", "collection": "Test"}
    assert "doc-unmapped" not in labels


def test_resolve_doc_labels_covers_many_ids_in_one_call(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    doc_ids = []
    for i in range(5):
        file_id = _add_file(cf_repo, sha256=f"s{i}")
        doc_id = f"doc-{i}"
        repo.upsert(
            corpus_file_id=file_id,
            corpus_id=CORPUS_ID,
            source_stable_id=f"graph:{i}",
            source_doc_id=doc_id,
        )
        doc_ids.append(doc_id)
    labels = repo.resolve_doc_labels(doc_ids)
    assert set(labels) == set(doc_ids)
    for doc_id in doc_ids:
        assert labels[doc_id]["collection"] == "Test"


def test_cascade_delete_removes_mapping(pg_engine_at_head, monkeypatch):
    """corpus_file_id FK ON DELETE CASCADE: deleting the corpus_files row
    removes its source mapping too."""
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    file_id = _add_file(cf_repo)
    repo.upsert(corpus_file_id=file_id, corpus_id=CORPUS_ID, source_stable_id="graph:abc123")
    cf_repo.delete(file_id)
    assert repo.get(file_id) is None
    assert repo.resolve(CORPUS_ID, "graph:abc123") is None


def test_graph_anchored_paths_narrows_to_whole_path_segments(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    for index, (stable_id, path) in enumerate(
        [
            ("graph:in", "Projects/Aurora/a.md"),
            ("graph:nested", "Projects/Aurora/Deep/b.md"),
            ("graph:sibling", "Projects/Aurora2/c.md"),
            ("upload:x", "Projects/Aurora/d.md"),
        ]
    ):
        file_id = _add_file(cf_repo, sha256=f"s{index}", path=path)
        repo.upsert(corpus_file_id=file_id, corpus_id=CORPUS_ID, source_stable_id=stable_id)

    later = repo.db_now() + timedelta(minutes=1)
    assert sorted(repo.graph_anchored_paths(CORPUS_ID, "Projects/Aurora", updated_before=later)) == [
        ("graph:in", "Projects/Aurora/a.md"),
        ("graph:nested", "Projects/Aurora/Deep/b.md"),
    ]
    assert len(repo.graph_anchored_paths(CORPUS_ID, "", updated_before=later)) == 3
    assert repo.graph_anchored_paths("col_other", "", updated_before=later) == []


def test_graph_anchored_paths_leaves_out_rows_written_after_the_listing_began(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    old_id = _add_file(cf_repo, sha256="old", path="Projects/Aurora/old.md")
    repo.upsert(corpus_file_id=old_id, corpus_id=CORPUS_ID, source_stable_id="graph:old")
    listing_started_at = repo.db_now()
    new_id = _add_file(cf_repo, sha256="new", path="Projects/Aurora/new.md")
    repo.upsert(corpus_file_id=new_id, corpus_id=CORPUS_ID, source_stable_id="graph:new")

    assert repo.graph_anchored_paths(CORPUS_ID, "Projects/Aurora", updated_before=listing_started_at) == [
        ("graph:old", "Projects/Aurora/old.md")
    ]
    later = listing_started_at + timedelta(minutes=1)
    assert len(repo.graph_anchored_paths(CORPUS_ID, "Projects/Aurora", updated_before=later)) == 2


class _Readable:
    """The one scope method the source-details read uses, with an optional
    hidden file standing in for a file the reader cannot open."""

    def __init__(self, hidden: str | None = None) -> None:
        self.hidden = hidden

    def readable_file_sources(self, alias):
        from types import SimpleNamespace

        if self.hidden is None:
            return SimpleNamespace(text=f"corpus_file_sources AS {alias}", params={})
        return SimpleNamespace(
            text=f"(SELECT * FROM corpus_file_sources WHERE corpus_file_id <> :hidden) AS {alias}",
            params={"hidden": self.hidden},
        )


def test_source_details_carry_link_change_time_and_author(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    linked = _add_file(cf_repo, sha256="s1")
    dated_only = _add_file(cf_repo, sha256="s2")
    bare = _add_file(cf_repo, sha256="s3")
    repo.upsert(corpus_file_id=linked, corpus_id=CORPUS_ID, source_stable_id="graph:1", source_url="https://x/1")
    repo.upsert(corpus_file_id=dated_only, corpus_id=CORPUS_ID, source_stable_id="graph:2")
    repo.upsert(corpus_file_id=bare, corpus_id=CORPUS_ID, source_stable_id="graph:3")
    changed = datetime(2026, 10, 6, 14, 30, tzinfo=UTC)
    repo.set_source_revision(linked, changed, "Anna Fields")
    repo.set_source_modified_at(dated_only, changed)

    details = repo.source_details_for_ids(_Readable(), [linked, dated_only, bare, "missing"])

    assert details[linked] == {
        "source_url": "https://x/1",
        "source_modified_at": changed,
        "source_modified_by": "Anna Fields",
    }
    assert details[dated_only]["source_url"] is None
    assert details[dated_only]["source_modified_by"] is None
    assert bare not in details and "missing" not in details

    repo.set_source_revision(linked, changed - timedelta(days=1), "Petr Novák")
    assert repo.get(linked)["source_modified_at"] == changed
    assert repo.get(linked)["source_modified_by"] == "Anna Fields"
    later = changed + timedelta(days=1)
    repo.set_source_revision(linked, later, None)
    assert repo.get(linked)["source_modified_at"] == later
    assert repo.get(linked)["source_modified_by"] is None


def test_source_details_only_read_files_the_scope_can_read(pg_engine_at_head, monkeypatch):
    repo, cf_repo = _make_repo(pg_engine_at_head, monkeypatch)
    shown = _add_file(cf_repo, sha256="s1")
    hidden = _add_file(cf_repo, sha256="s2")
    for n, file_id in enumerate((shown, hidden)):
        repo.upsert(corpus_file_id=file_id, corpus_id=CORPUS_ID, source_stable_id=f"graph:{n}")
        repo.set_source_revision(file_id, datetime(2026, 10, 6, tzinfo=UTC), "Anna Fields")

    assert set(repo.source_details_for_ids(_Readable(hidden=hidden), [shown, hidden])) == {shown}
