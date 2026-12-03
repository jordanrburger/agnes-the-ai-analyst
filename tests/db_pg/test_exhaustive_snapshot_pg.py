from pathlib import Path

import pytest
import sqlalchemy as sa

from src.ingest.exhaustive import ExhaustiveQuery
from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections

pytestmark = pytest.mark.pg_only


@pytest.fixture
def factory(pg_engine_at_head, monkeypatch, tmp_path):
    from src import db_pg, repositories

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db_pg.dispose()
    db_pg.get_engine()
    repositories.users_repo().create("reader", "reader@example.org", "Reader")
    repositories.users_repo().create("other", "other@example.org", "Other")
    return repositories


def _collection(factory, slug, owner="reader"):
    return factory.file_corpora_repo().create(name=slug, slug=slug, description=None, created_by=owner)


def _add(factory, corpus, key, *, status="indexed"):
    from src.file_storage import store_corpus_bytes

    data = f"## records\n\n| key | name |\n| --- | --- |\n| {key} | {key} |".encode()
    blob = store_corpus_bytes(corpus, f"{key}.md", data)
    repo = factory.corpus_files_repo()
    file_id = repo.add(
        corpus_id=corpus,
        filename=f"{key}.md",
        sha256=blob.sha256,
        file_type="md",
        size_bytes=blob.size_bytes,
        storage_path=blob.storage_path,
    )
    repo.set_status(file_id, status=status)
    return file_id, blob


READER = {"id": "reader", "email": "reader@example.org"}
QUERY = ExhaustiveQuery("list", "records", "key", "name")


def test_authorized_collections_include_unindexed_rows_and_do_not_disclose_an_unreadable_scope(factory):
    first = _collection(factory, "first")
    second = _collection(factory, "second")
    denied = _collection(factory, "hidden", owner="other")
    one_id, one_blob = _add(factory, first, "one")
    two_id, two_blob = _add(factory, second, "two")
    _add(factory, denied, "sensitive")
    noted = []
    result = run_exhaustive_for_collections(READER, [first, second], QUERY, note_file_revisions=noted.extend)
    assert set(noted) == {(one_id, one_blob.sha256), (two_id, two_blob.sha256)}
    assert result.status == "complete"
    assert {item.values for item in result.items} == {("one",), ("two",)}
    hidden = run_exhaustive_for_collections(READER, [first, denied], QUERY)
    assert hidden == run_exhaustive_for_collections(READER, [first, "missing"], QUERY)
    assert hidden.status == "incomplete" and not hidden.items
    file_id, _ = _add(factory, first, "three", status="pending")
    assert run_exhaustive_for_collections(READER, [first, second], QUERY) == hidden
    factory.corpus_files_repo().set_status(file_id, status="rejected")
    assert run_exhaustive_for_collections(READER, [first, second], QUERY) == hidden


@pytest.mark.parametrize("change", ["owner", "file", "addition", "bytes"])
def test_revalidates_every_readable_file_at_release(factory, pg_engine_at_head, monkeypatch, change):
    from src.ingest import exhaustive_snapshot as service

    corpus = _collection(factory, "visible")
    _, blob = _add(factory, corpus, "one")
    run = service.execute_exhaustive_query

    def interleave(query, snap, revalidate):
        assert snap.complete and len(snap.documents) == 1
        if change == "owner":
            with pg_engine_at_head.begin() as conn:
                conn.execute(sa.text("UPDATE file_corpora SET created_by='other' WHERE id=:id"), {"id": corpus})
        elif change == "file":
            factory.corpus_files_repo().set_status(snap.documents[0].file_id, status="processing")
        elif change == "addition":
            _add(factory, corpus, "new")
        else:
            path = Path(blob.storage_path)
            path.write_bytes(path.read_bytes().replace(b"one", b"two"))
        return run(query, snap, revalidate)

    monkeypatch.setattr(service, "execute_exhaustive_query", interleave)
    result = run_exhaustive_for_collections(READER, [corpus], QUERY)
    assert result.status == "incomplete" and result.items == () and result.total is None


def test_unreadable_sharepoint_file_in_same_collection_contributes_neither_text_nor_coverage_status(
    factory, monkeypatch
):
    from src.sharepoint_access import read_model

    monkeypatch.setattr(read_model, "current", lambda: "document")
    corpus = _collection(factory, "mixed")
    _add(factory, corpus, "visible")
    repo = factory.corpus_files_repo()
    hidden_id = repo.add(
        corpus_id=corpus,
        filename="confidential.md",
        sha256="unreadable",
        file_type="md",
        size_bytes=1,
        storage_path=None,
        sp_origin="sharepoint",
    )
    pending = run_exhaustive_for_collections(READER, [corpus], QUERY)
    assert pending.status == "complete" and [item.values for item in pending.items] == [("visible",)]
    repo.set_status(hidden_id, status="indexed")
    assert run_exhaustive_for_collections(READER, [corpus], QUERY) == pending


@pytest.mark.parametrize("managed", [False, True])
def test_document_counts_compute_over_complete_dated_files_and_recheck_their_revision(factory, monkeypatch, managed):
    from datetime import UTC, date, datetime, timedelta

    from src.file_storage import store_corpus_bytes
    from src.ingest import document_counts as counts

    corpus = _collection(factory, "notes")
    if managed:
        factory.source_connections_repo().create(id="notes-source", name="Source", source_type="test", config={})
        access = factory.document_reader_access_repo()
        assert access.reserve_collection("notes-source", corpus)
    entries = []
    for name, data in [
        ("Notes 20240131.md", b"term"),
        ("Notes 2024 02 01.md", b"term midterm. TERMish\n" + b"." * 5_000 + b"Term, x_term"),
        ("Notes 2024 02 01.md", b"term midterm. TERMish\n" + b"." * 5_000 + b"Term, x_term"),
        ("Notes 29.02.2024.md", "termish क कि İ".encode()),
        ("Notes 20240301.md", b"term"),
    ]:
        blob = store_corpus_bytes(corpus, name, data)
        repo = factory.corpus_files_repo()
        file_id = repo.add(
            corpus_id=corpus,
            filename=name,
            sha256=blob.sha256,
            file_type="md",
            size_bytes=blob.size_bytes,
            storage_path=blob.storage_path,
        )
        repo.set_status(file_id, status="indexed")
        entries.append((file_id, blob))
    query = counts.DocumentCountsQuery("notes", "prefix", date(2024, 2, 1), date(2024, 2, 29), "term")
    if managed:
        assert access.bind("notes-source", "reader", corpus, "subject")
        refresh = access.begin_refresh("notes-source", "reader", "subject")
        assert access.publish(
            refresh,
            {fid: blob.sha256 for fid, blob in entries},
            "cursor",
            verified_at=datetime.now(UTC),
            lifetime=timedelta(minutes=5),
        )
    noted = []
    protected = []
    result = counts.run_document_counts(
        READER, corpus, query, note_file_revisions=noted.extend, note_managed_file_revisions=protected.extend
    )
    assert result.status == "complete" and result.inventory_files == 5
    assert result.by_month == {"2024-02": 3} and result.matched_files == 3 and result.distinct_contents == 2
    assert result.files_with_word == 2 and result.total_occurrences == 4
    assert [f.occurrences for f in result.files] == [2, 2, 0]
    assert set(protected if managed else noted) == {(file_id, blob.sha256) for file_id, blob in entries}
    assert not (noted if managed else protected)
    exact = counts.run_document_counts(READER, corpus, counts.DocumentCountsQuery("Notes 2024 02 01"))
    assert exact.matched_files == 2 and exact.distinct_contents == 1 and exact.total_occurrences is None
    for word in ("क", "कि", "İ"):
        unicode_count = counts.run_document_counts(
            READER, corpus, counts.DocumentCountsQuery("Notes 29.02.2024", word=word)
        )
        assert unicode_count.total_occurrences == 1
    compact = counts.run_document_counts(
        READER,
        corpus,
        counts.DocumentCountsQuery("Notes 20240131", date_from=date(2024, 1, 31), date_to=date(2024, 1, 31)),
    )
    assert compact.matched_files == 1 and compact.by_month == {"2024-01": 1}
    every = counts.run_document_counts(READER, corpus, counts.DocumentCountsQuery())
    assert every.status == "complete" and every.matched_files == every.inventory_files == 5
    count = counts._count

    def interleave(*args):
        counted = count(*args)
        Path(entries[1][1].storage_path).write_bytes(b"." * entries[1][1].size_bytes)
        return counted

    monkeypatch.setattr(counts, "_count", interleave)
    noted.clear()
    protected.clear()
    failed = counts.run_document_counts(
        READER, corpus, query, note_file_revisions=noted.extend, note_managed_file_revisions=protected.extend
    )
    assert failed.status == "incomplete" and failed.total_occurrences is None and not failed.files
    assert not noted and not protected


@pytest.mark.parametrize("name", ["Undated", "Report 02/03/2024", "Bad 20240231", "Two 01.01.2024 2024-03-01"])
def test_document_counts_with_an_unresolved_filename_date_withhold_partial_results(factory, name):
    from datetime import date

    from src.ingest.document_counts import DocumentCountsQuery, run_document_counts

    corpus = _collection(factory, "mixed-dates")
    _add(factory, corpus, "Meeting 2024-01-01")
    _add(factory, corpus, "Meeting " + name)
    result = run_document_counts(READER, corpus, DocumentCountsQuery("Meeting ", "prefix", date(2024, 1, 1)))
    assert result.reason == "unresolved_filename_date" and result.status == "incomplete"
    assert result.matched_files is None and result.total_occurrences is None and not result.files


def test_narrow_log_count_in_a_large_inventory_preserves_coverage_and_rechecks_membership(
    factory, pg_engine_at_head, monkeypatch
):
    from src.file_storage import store_corpus_bytes
    from src.ingest import document_counts as counts

    corpus = _collection(factory, "large")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "SELECT 'photo-' || n, :corpus, 'photo-' || n || '.tiff', '', 'rejected' FROM generate_series(1, 5000) n"
            ),
            {"corpus": corpus},
        )
    for ext in ("log", "text"):
        filename = "Build." + ext
        blob = store_corpus_bytes(corpus, filename, b"Error, ERROR. not_an_error")
        files = factory.corpus_files_repo()
        fid = files.add(
            corpus_id=corpus,
            filename=filename,
            sha256=blob.sha256,
            size_bytes=blob.size_bytes,
            storage_path=blob.storage_path,
            file_type=ext,
        )
        files.set_status(fid, status="indexed")
    revisions = []
    query = counts.DocumentCountsQuery("Build", word="error")
    result = counts.run_document_counts(READER, corpus, query, note_file_revisions=revisions.extend)
    assert result.status == "complete" and result.inventory_files == 5002
    assert len(revisions) == 5002 and ("photo-1", "") in revisions
    assert result.matched_files == 2 and result.total_occurrences == 4
    assert {row.filename for row in result.files} == {"Build.log", "Build.text"}
    unread = counts.run_document_counts(READER, corpus, counts.DocumentCountsQuery(word="error"))
    assert unread.status == "incomplete" and unread.total_occurrences is None and not unread.files

    count = counts._count

    def interleave(*args):
        result = count(*args)
        with pg_engine_at_head.begin() as conn:
            conn.execute(sa.text("UPDATE corpus_files SET filename='Build.tiff' WHERE id='photo-1'"))
        return result

    monkeypatch.setattr(counts, "_count", interleave)
    revisions.clear()
    changed = counts.run_document_counts(READER, corpus, query, note_file_revisions=revisions.extend)
    assert changed.status == "incomplete" and not changed.files and not revisions
