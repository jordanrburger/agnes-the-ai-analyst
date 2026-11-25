from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.ingest.source_sync import (
    IncomingDocument,
    IngestIncomplete,
    IngestRejected,
    SourceChange,
    sync_documents,
)

pytestmark = pytest.mark.pg_only

CORPUS_ID = "col_wiki"
EARLIER = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


@pytest.fixture
def repos(pg_engine_at_head, monkeypatch, tmp_path):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": CORPUS_ID, "slug": "wiki", "name": "Wiki", "by": "u"},
        )
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import src.repositories as factory

    return factory


@pytest.fixture
def indexed(repos, monkeypatch):
    seen: list[str] = []

    def fake_ingest_file(file_id, *, preloaded_text=None, image_count=0):
        seen.append(file_id)
        repos.corpus_files_repo().set_status(file_id, status="indexed")
        return "indexed"

    monkeypatch.setattr("src.ingest.runner.ingest_file", fake_ingest_file)
    return seen


def _doc(stable_id: str, markdown: str, **extra) -> IncomingDocument:
    return IncomingDocument(
        stable_id=stable_id,
        path=f"ENG/{stable_id}",
        filename=f"{stable_id}.md",
        markdown=markdown,
        source_url=f"https://wiki.example.com/pages/{stable_id}",
        **extra,
    )


class Wiki:
    def __init__(self) -> None:
        self.documents: dict[str, IncomingDocument] = {}
        self.log: list[tuple[str, bool]] = []

    def edit(self, document: IncomingDocument) -> None:
        self.documents[document.stable_id] = document
        self.log.append((document.stable_id, False))

    def remove(self, stable_id: str) -> None:
        self.documents.pop(stable_id, None)
        self.log.append((stable_id, True))

    def changes(self, cursor):
        start = int(cursor or 0)
        for position, (stable_id, deleted) in enumerate(self.log[start:], start + 1):
            yield SourceChange(stable_id, deleted=deleted, cursor=str(position))

    def download(self, stable_id):
        return self.documents[stable_id]


def test_a_source_adds_changes_and_removes_documents_and_a_resume_cursor_repeats_nothing(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("p1", "# Search design\n\nOne model per instance.", modified_at=EARLIER))
    wiki.edit(_doc("p2", "# Runbook\n\nRestart the worker."))

    first = sync_documents(wiki, CORPUS_ID)
    assert (first.added, first.updated, first.unchanged, first.deleted, first.failed) == (2, 0, 0, 0, {})
    assert first.cursor == "2"
    sources = repos.corpus_file_sources_repo()
    page_one = sources.resolve(CORPUS_ID, "p1")
    assert repos.corpus_files_repo().get(page_one)["path"] == "ENG/p1"
    assert sources.get(page_one)["source_url"] == "https://wiki.example.com/pages/p1"

    assert sync_documents(wiki, CORPUS_ID, first.cursor).cursor == "2"
    replay = sync_documents(wiki, CORPUS_ID)
    assert (replay.added, replay.updated, replay.unchanged) == (0, 0, 2)
    assert len(indexed) == 2

    wiki.edit(_doc("p1", "# Search design\n\nTwo models per instance.", modified_at=EARLIER + timedelta(hours=1)))
    wiki.remove("p2")
    second = sync_documents(wiki, CORPUS_ID, first.cursor)
    assert (second.added, second.updated, second.deleted) == (0, 1, 1)
    assert second.cursor == "4"
    assert sources.resolve(CORPUS_ID, "p1") == page_one
    assert sources.resolve(CORPUS_ID, "p2") is None
    assert repos.corpus_files_repo().get(page_one)["processing_status"] == "indexed"


def test_a_failing_document_is_reported_and_keeps_the_cursor_so_the_next_run_retries_it(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("good", "# Good\n\nText."))
    wiki.edit(_doc("empty", ""))
    wiki.edit(_doc("also-good", "# Also good\n\nText."))

    result = sync_documents(wiki, CORPUS_ID)

    assert (result.added, result.cursor) == (2, None)
    assert list(result.failed) == ["empty"]
    assert repos.corpus_file_sources_repo().resolve(CORPUS_ID, "good")
    assert repos.corpus_file_sources_repo().resolve(CORPUS_ID, "also-good")

    wiki.edit(_doc("empty", "# Filled in\n\nText."))
    retry = sync_documents(wiki, CORPUS_ID)
    assert (retry.added, retry.unchanged, retry.failed, retry.cursor) == (1, 3, {}, "4")


def test_an_older_revision_never_replaces_a_newer_one_and_a_foreign_filename_is_stored_as_markdown(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("p1", "# New", modified_at=EARLIER + timedelta(hours=2)))
    sync_documents(wiki, CORPUS_ID)
    wiki.edit(_doc("p1", "# Old", modified_at=EARLIER))
    stale = sync_documents(wiki, CORPUS_ID, "1")

    file_id = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p1")
    assert (stale.updated, stale.unchanged) == (0, 1)
    assert repos.corpus_files_repo().get(file_id)["filename"] == "p1.md"

    html_named = IncomingDocument(stable_id="p3", path="ENG/p3", filename="page.html", markdown="# Page\n\nText.")
    wiki.edit(html_named)
    sync_documents(wiki, CORPUS_ID, "2")
    stored = repos.corpus_files_repo().get(repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p3"))
    assert stored["filename"] == "page.html.md"


@pytest.mark.parametrize(("status", "error"), [("rejected", IngestRejected), ("needs_review", IngestIncomplete)])
def test_a_document_the_index_does_not_finish_is_a_failure_of_that_document(repos, monkeypatch, status, error):
    def unfinished(file_id, *, preloaded_text=None, image_count=0):
        repos.corpus_files_repo().set_status(file_id, status=status, detail={"reason": "no chunks"})
        return status

    monkeypatch.setattr("src.ingest.runner.ingest_file", unfinished)
    wiki = Wiki()
    wiki.edit(_doc("p1", "# Page\n\nText."))

    result = sync_documents(wiki, CORPUS_ID)

    assert result.added == 0 and result.cursor is None
    assert result.failed["p1"].startswith(error.__name__)


def test_a_document_without_text_is_refused(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("blank", "  \n\t "))

    result = sync_documents(wiki, CORPUS_ID)

    assert result.added == 0 and result.failed["blank"].startswith("EmptyDocument")


def test_a_delete_that_follows_an_edit_of_the_same_document_clears_the_failed_download(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("p1", "# Page\n\nText."))
    wiki.remove("p1")

    result = sync_documents(wiki, CORPUS_ID)

    assert (result.failed, result.cursor) == ({}, "2")


def test_two_documents_that_swap_paths_converge_in_two_runs_and_lose_nothing(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("a", "# A\n\nFirst."))
    wiki.edit(_doc("b", "# B\n\nSecond."))
    sync_documents(wiki, CORPUS_ID)
    files = repos.corpus_files_repo()
    sources = repos.corpus_file_sources_repo()
    id_a, id_b = sources.resolve(CORPUS_ID, "a"), sources.resolve(CORPUS_ID, "b")

    wiki.edit(IncomingDocument("a", "ENG/b", "a.md", "# A\n\nFirst, moved."))
    wiki.edit(IncomingDocument("b", "ENG/a", "b.md", "# B\n\nSecond, moved."))
    first = sync_documents(wiki, CORPUS_ID, "2")

    assert list(first.failed) == ["a"] and first.failed["a"].startswith("PathTaken")
    assert first.cursor == "2"
    assert files.get(id_b)["path"] == "ENG/a"
    assert files.get(id_a)["path"] == "ENG/b~a"

    second = sync_documents(wiki, CORPUS_ID, "2")

    assert (second.failed, second.cursor) == ({}, "4")
    assert files.get(id_a)["path"] == "ENG/b" and files.get(id_b)["path"] == "ENG/a"
    assert sources.resolve(CORPUS_ID, "a") == id_a and sources.resolve(CORPUS_ID, "b") == id_b


def test_a_new_document_on_a_path_held_by_another_document_never_takes_its_row(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("a", "# A\n\nFirst."))
    sync_documents(wiki, CORPUS_ID)
    sources = repos.corpus_file_sources_repo()
    id_a = sources.resolve(CORPUS_ID, "a")

    wiki.edit(IncomingDocument("c", "ENG/a", "c.md", "# C\n\nNew page on the old path."))
    result = sync_documents(wiki, CORPUS_ID, "1")

    assert result.failed["c"].startswith("PathTaken")
    assert sources.resolve(CORPUS_ID, "a") == id_a
    assert sources.resolve(CORPUS_ID, "c") != id_a


def test_a_synced_document_is_chunked_and_searchable_through_the_real_index(repos, monkeypatch):
    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: None)
    wiki = Wiki()
    wiki.edit(_doc("p1", "# Search design\n\nOne embedding model per instance.\n\n## Goals\n\nFind pages by words."))

    result = sync_documents(wiki, CORPUS_ID)

    file_id = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p1")
    assert (result.added, result.failed) == (1, {})
    assert repos.corpus_files_repo().get(file_id)["processing_status"] == "indexed"
    texts = repos.corpus_chunks_repo().list_text_for_file(file_id)
    assert texts and "embedding model per instance" in " ".join(texts)


def test_a_temporary_path_held_by_another_document_is_refused_without_writing(repos, indexed):
    wiki = Wiki()
    wiki.edit(_doc("a", "# A\n\nFirst."))
    wiki.edit(IncomingDocument("d", "ENG/a~c", "d.md", "# D\n\nA page whose path looks like a temporary one."))
    sync_documents(wiki, CORPUS_ID)
    sources = repos.corpus_file_sources_repo()
    id_a, id_d = sources.resolve(CORPUS_ID, "a"), sources.resolve(CORPUS_ID, "d")

    wiki.edit(IncomingDocument("c", "ENG/a", "c.md", "# C\n\nNew page on a held path."))
    result = sync_documents(wiki, CORPUS_ID, "2")

    assert result.failed["c"].startswith("PathTaken") and sources.resolve(CORPUS_ID, "c") is None
    assert (sources.resolve(CORPUS_ID, "a"), sources.resolve(CORPUS_ID, "d")) == (id_a, id_d)


class Sequence:
    def __init__(self, documents: list[IncomingDocument]) -> None:
        self.documents = list(documents)

    def changes(self, cursor):
        for position, document in enumerate(list(self.documents), 1):
            yield SourceChange(document.stable_id, cursor=str(position))

    def download(self, stable_id):
        return self.documents.pop(0)


def test_a_blank_older_revision_is_skipped_as_stale_and_does_not_block_the_cursor(repos, indexed):
    newer = _doc("p1", "# New\n\nText.", modified_at=EARLIER + timedelta(hours=2))
    assert sync_documents(Sequence([newer]), CORPUS_ID).added == 1

    result = sync_documents(Sequence([_doc("p1", "", modified_at=EARLIER)]), CORPUS_ID)

    assert (result.unchanged, result.failed, result.cursor) == (1, {}, "1")


def test_a_stale_revision_does_not_clear_the_failure_of_the_same_document(repos, monkeypatch):
    def unfinished(file_id, *, preloaded_text=None, image_count=0):
        repos.corpus_files_repo().set_status(file_id, status="needs_review")
        return "needs_review"

    monkeypatch.setattr("src.ingest.runner.ingest_file", unfinished)
    newer = _doc("p1", "# New\n\nText.", modified_at=EARLIER + timedelta(hours=2))
    older = _doc("p1", "# Old\n\nText.", modified_at=EARLIER)

    result = sync_documents(Sequence([newer, older]), CORPUS_ID)

    assert list(result.failed) == ["p1"] and result.cursor is None


@pytest.mark.parametrize("adopt", [False, True])
def test_a_hand_uploaded_row_is_adopted_only_when_the_sink_is_told_to(repos, indexed, adopt):
    from app.api.collections import _upsert_corpus_file
    from src.ingest.source_sync import CollectionSink

    manual_id, _, _ = _upsert_corpus_file(
        CORPUS_ID,
        path="ENG/p9",
        stable_id=None,
        source_doc_id=None,
        source_sha256_meta=None,
        filename="p9.md",
        sha256="manual",
        file_type="md",
        size_bytes=5,
        storage_path="/blobs/manual.md",
        sources_repo=None,
    )

    result = sync_documents(
        Sequence([_doc("p9", "# Synced\n\nText.")]), CORPUS_ID, sink=CollectionSink(adopt_unmapped_paths=adopt)
    )

    mapped = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p9")
    if adopt:
        assert result.failed == {} and mapped == manual_id
    else:
        assert result.failed["p9"].startswith("PathTaken") and mapped != manual_id
        assert repos.corpus_files_repo().get(manual_id)["sha256"] == "manual"


def test_a_mapped_document_that_moves_onto_a_hand_upload_never_loses_its_chunks_even_when_adoption_is_on(
    repos, indexed
):
    from app.api.collections import _upsert_corpus_file
    from src.ingest.source_sync import CollectionSink

    sync_documents(Sequence([_doc("p1", "# One\n\nText.")]), CORPUS_ID)
    mapped_id = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p1")
    manual_id, _, _ = _upsert_corpus_file(
        CORPUS_ID,
        path="ENG/moved",
        stable_id=None,
        source_doc_id=None,
        source_sha256_meta=None,
        filename="moved.md",
        sha256="manual",
        file_type="md",
        size_bytes=5,
        storage_path="/blobs/manual.md",
        sources_repo=None,
    )

    moved = IncomingDocument("p1", "ENG/moved", "p1.md", "# One\n\nEdited and moved.")
    result = sync_documents(Sequence([moved]), CORPUS_ID, sink=CollectionSink(adopt_unmapped_paths=True))

    assert result.failed["p1"].startswith("PathTaken")
    assert repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p1") == mapped_id
    assert repos.corpus_files_repo().get(manual_id)["sha256"] == "manual"


def test_reader_publication_is_revision_bound_and_cannot_reopen_revoked_access(repos, indexed, pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES ('first', 'a@example.org'), ('second', 'b@example.org')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO source_connections (id, name, source_type, config) VALUES ('source', 'Test', 'test', '{}')"
            )
        )

    readers = repos.document_reader_access_repo()
    assert readers.reserve_collection("source", CORPUS_ID)
    assert readers.is_reserved(CORPUS_ID)
    assert not readers.reserve_collection("source", CORPUS_ID)

    wiki = Wiki()
    wiki.edit(_doc("first", "One"))
    wiki.edit(_doc("second", "Two"))
    assert sync_documents(wiki, CORPUS_ID).failed == {}
    first_file, second_file = indexed
    files = repos.corpus_files_repo()
    revisions = {file_id: files.get(file_id)["sha256"] for file_id in indexed}

    def publish(refresh, selected):
        return readers.publish(
            refresh,
            {file_id: revisions[file_id] for file_id in selected},
            "cursor",
            verified_at=datetime.now(UTC),
            lifetime=timedelta(minutes=5),
        )

    assert readers.bind("source", "first", CORPUS_ID, "subject-one")
    assert readers.bind("source", "second", CORPUS_ID, "subject-two")
    assert readers.begin_refresh("source", "first", "subject-two") is None
    first = readers.begin_refresh("source", "first", "subject-one")
    second = readers.begin_refresh("source", "second", "subject-two")
    assert publish(first, [first_file])
    assert publish(second, [second_file])
    assert readers.visible_file_ids("source", "first") == {first_file}
    assert readers.visible_file_ids("source", "second") == {second_file}

    first = readers.begin_refresh("source", "first", "subject-one")
    assert first.cursor == "cursor"
    assert readers.visible_file_ids("source", "first") == set()
    readers.revoke("source", "first")
    assert not publish(first, [first_file])
    assert readers.visible_file_ids("source", "first") == set()
    assert readers.visible_file_ids("source", "second") == {second_file}

    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sha256 = 'new' WHERE id = :id"), {"id": second_file})
    assert readers.visible_file_ids("source", "second") == set()
    second = readers.begin_refresh("source", "second", "subject-two")
    with pytest.raises(ValueError, match="unavailable documents"):
        publish(second, [second_file])
    assert readers.visible_file_ids("source", "second") == set()
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM source_connections WHERE id = 'source'"))
    assert readers.is_reserved(CORPUS_ID)
    assert readers.visible_file_ids("source", "first") == set()
