from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.ingest.source_sync import IncomingDocument, IngestRejected, SourceChange, sync_documents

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


@pytest.fixture(autouse=True)
def _collection_accepts_pipeline_writes():
    from unittest import mock

    with mock.patch("app.api.collections.source_managing_connection", return_value=None):
        yield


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


def test_a_document_the_index_rejects_is_a_failure_of_that_document(repos, monkeypatch):
    def rejecting(file_id, *, preloaded_text=None, image_count=0):
        repos.corpus_files_repo().set_status(file_id, status="rejected", detail={"reason": "bad text"})
        return "rejected"

    monkeypatch.setattr("src.ingest.runner.ingest_file", rejecting)
    wiki = Wiki()
    wiki.edit(_doc("p1", "# Page\n\nText."))

    result = sync_documents(wiki, CORPUS_ID)

    assert result.added == 0 and list(result.failed) == ["p1"]
    assert result.failed["p1"].startswith(IngestRejected.__name__)
