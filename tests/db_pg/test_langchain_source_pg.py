from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.ingest.langchain_source import DuplicateDocumentId, LangChainSource, MissingDocumentId, UnsafeDeletion
from src.ingest.retrieval import search
from src.ingest.source_sync import sync_documents
from tests.helpers.read_scope import collection_scope

pytestmark = pytest.mark.pg_only

CORPUS_ID = "col_loader"


@dataclass
class Page:
    page_content: str
    metadata: dict = field(default_factory=dict)


class Loader:
    def __init__(self, *pages: Page) -> None:
        self.pages = list(pages)

    def lazy_load(self):
        yield from self.pages


@pytest.fixture
def repos(pg_engine_at_head, monkeypatch, tmp_path):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": CORPUS_ID, "slug": "loader", "name": "Loader", "by": "u"},
        )
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import src.repositories as factory

    return factory


def _source(*pages: Page, prefix: str = "docs") -> LangChainSource:
    return LangChainSource(Loader(*pages), CORPUS_ID, prefix)


def _found(term: str) -> set[str]:
    return {hit["filename"] for hit in search(collection_scope([CORPUS_ID]), term)}


def test_loader_output_is_chunked_searchable_kept_when_unchanged_and_removed_when_the_loader_drops_it(repos):
    first = sync_documents(
        _source(
            Page("Quarterly forecast uses the zephyrine model.", {"source": "https://wiki.example.com/forecast"}),
            Page("Onboarding checklist for the quokka team.", {"source": "https://wiki.example.com/onboarding"}),
        ),
        CORPUS_ID,
    )
    assert (first.added, first.failed) == (2, {})
    assert _found("zephyrine") == {"forecast.md"}
    forecast = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "docs:https://wiki.example.com/forecast")
    assert repos.corpus_file_sources_repo().get(forecast)["source_url"] == "https://wiki.example.com/forecast"

    again = sync_documents(
        _source(
            Page("Quarterly forecast uses the zephyrine model.", {"source": "https://wiki.example.com/forecast"}),
            Page("Onboarding checklist for the quokka team.", {"source": "https://wiki.example.com/onboarding"}),
        ),
        CORPUS_ID,
    )
    assert (again.added, again.updated, again.unchanged) == (0, 0, 2)

    edited = sync_documents(
        _source(
            Page("Quarterly forecast now uses the marmoset model.", {"source": "https://wiki.example.com/forecast"})
        ),
        CORPUS_ID,
    )
    assert (edited.updated, edited.deleted) == (1, 1)
    assert _found("marmoset") == {"forecast.md"}
    assert _found("zephyrine") == set()
    assert _found("quokka") == set()
    assert repos.corpus_file_sources_repo().resolve(CORPUS_ID, "docs:https://wiki.example.com/forecast") == forecast


def test_pages_of_one_source_become_one_document_ambiguous_ids_fail_loudly_and_signed_urls_lose_their_secrets(repos):
    pages = [
        Page("page one", {"source": "/data/a.pdf", "page": 0}),
        Page("page two", {"source": "/data/a.pdf", "page": 1}),
    ]
    result = sync_documents(_source(*pages), CORPUS_ID)
    assert (result.added, result.failed) == (1, {})
    file_id = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "docs:/data/a.pdf")
    assert repos.corpus_files_repo().get(file_id)["path"] == "docs/data/a.pdf"
    assert "page one\n\npage two" in " ".join(c["text"] for c in repos.corpus_chunks_repo().list_for_file(file_id))

    with pytest.raises(DuplicateDocumentId):
        list(_source(Page("x", {"source": "a"}), Page("y", {"source": "b"}), Page("z", {"source": "a"})).changes(None))
    with pytest.raises(MissingDocumentId):
        list(_source(Page("x", {})).changes(None))
    keyed = LangChainSource(Loader(Page("x", {"uuid": "u1", "source": "ignored"})), CORPUS_ID, "docs", id_key="uuid")
    assert [c.stable_id for c in keyed.changes(None) if not c.deleted] == ["docs:u1"]

    source = LangChainSource(
        Loader(
            Page(
                "line1\r\nline2\rline3",
                {"source": "https://user:secret@files.example.com/reports/q3.pdf?sig=abc123#page=2"},
            )
        ),
        CORPUS_ID,
        "docs",
    )
    (change,) = (c for c in source.changes(None) if not c.deleted)
    document = source.download(change.stable_id)
    stored = " ".join((document.stable_id, document.path, document.filename, document.source_url))
    assert "secret" not in stored and "abc123" not in stored and "#" not in stored
    assert document.stable_id == "docs:https://files.example.com/reports/q3.pdf"
    assert document.path == "docs/files.example.com/reports/q3.pdf"
    assert document.markdown == "line1\r\nline2\rline3"

    for raw, expected in (
        ("s3://AKIA:topsecret@bucket/key.pdf?X-Amz-Signature=abc#frag", "docs:s3://bucket/key.pdf"),
        ("ftp://user:pw@host:21/a/b.txt", "docs:ftp://host:21/a/b.txt"),
        ("file:///data/a.pdf?token=zzz", "docs:file:///data/a.pdf"),
    ):
        (change,) = (
            c
            for c in LangChainSource(Loader(Page("t", {"source": raw})), CORPUS_ID, "docs").changes(None)
            if not c.deleted
        )
        assert change.stable_id == expected


def test_an_empty_listing_deletes_nothing_and_a_source_never_deletes_another_sources_documents(repos):
    sync_documents(_source(Page("kept text", {"source": "a"}), prefix="my_docs"), CORPUS_ID)
    sync_documents(_source(Page("other text", {"source": "a"}), prefix="myXdocs"), CORPUS_ID)

    nothing = sync_documents(_source(prefix="my_docs"), CORPUS_ID)
    assert (nothing.deleted, nothing.added) == (0, 0)

    replaced = sync_documents(_source(Page("new text", {"source": "b"}), prefix="my_docs"), CORPUS_ID)
    assert (replaced.added, replaced.deleted) == (1, 1)
    sources = repos.corpus_file_sources_repo()
    assert sources.resolve(CORPUS_ID, "my_docs:a") is None
    assert sources.resolve(CORPUS_ID, "myXdocs:a") is not None

    emptied = sync_documents(LangChainSource(Loader(), CORPUS_ID, "my_docs", trust_empty_listing=True), CORPUS_ID)
    assert emptied.deleted == 1
    assert sources.resolve(CORPUS_ID, "my_docs:b") is None
    assert sources.resolve(CORPUS_ID, "myXdocs:a") is not None


def test_a_listing_that_would_remove_most_documents_is_refused_unless_forced_and_small_sets_are_exempt(repos):
    def run(*names: str, prefix: str = "docs", **options):
        loader = Loader(*(Page(f"text of {name}", {"source": name}) for name in names))
        return sync_documents(LangChainSource(loader, CORPUS_ID, prefix, **options), CORPUS_ID)

    sources = repos.corpus_file_sources_repo()
    run("a", "b", "c")

    with pytest.raises(UnsafeDeletion):
        run("a", guard_floor=2)
    assert {sources.resolve(CORPUS_ID, f"docs:{name}") is not None for name in "abc"} == {True}

    assert run("a", guard_floor=2, allow_mass_delete=True).deleted == 2

    run("a", "b")
    assert run("a").deleted == 1

    run("a", "b", "c", prefix="grow")
    for _ in range(2):
        with pytest.raises(UnsafeDeletion):
            run("a", "x", "y", "z", prefix="grow", guard_floor=2)
    assert sources.resolve(CORPUS_ID, "grow:x") is None

    for bad in ("", "wiki:archive"):
        with pytest.raises(ValueError):
            LangChainSource(Loader(), CORPUS_ID, bad)


def test_title_and_modified_keys_name_the_file_and_stamp_the_revision_without_touching_the_id_based_path(repos):
    pages = [
        Page("one", {"source": "https://docs.example.com/d/1", "title": "Plan/Q3", "when": "2026-11-20T10:00:00Z"}),
        Page("two", {"source": "https://docs.example.com/d/2", "title": "Plan/Q3", "when": "not a time"}),
    ]
    source = LangChainSource(Loader(*pages), CORPUS_ID, "docs", title_key="title", modified_key="when")
    documents = [source.download(c.stable_id) for c in source.changes(None) if not c.deleted]
    assert [d.filename for d in documents] == ["Plan Q3", "Plan Q3"]
    assert [d.path for d in documents] == ["docs/docs.example.com/d/1", "docs/docs.example.com/d/2"]
    assert [d.modified_at for d in documents] == [datetime(2026, 11, 20, 10, 0, tzinfo=UTC), None]


def test_two_drive_connections_on_one_collection_never_delete_each_others_documents_and_updates_keep_the_sync_record(
    repos, monkeypatch
):
    from fastapi import BackgroundTasks, HTTPException

    from app.api.admin_source_connections import (
        CreateConnectionBody,
        UpdateConnectionBody,
        _create_connection_row,
        _update_connection_under_lease,
    )
    from connectors.google_drive import sync as drive_sync

    listings: dict[str, list[str]] = {"conn-1": ["a", "b"], "conn-2": ["c"]}

    def fake_open_loader(connection_id, config):
        if listings[connection_id] is None:
            raise RuntimeError("boom")
        pages = [
            Page(
                f"text of {doc}",
                {"source": f"https://docs.google.com/document/d/{doc}", "title": doc, "when": "2026-11-20T10:00:00Z"},
            )
            for doc in listings[connection_id]
        ]
        return Loader(*pages)

    monkeypatch.setattr(drive_sync, "_open_loader", fake_open_loader)
    connections = repos.source_connections_repo()
    for connection_id in listings:
        connections.create(
            id=connection_id,
            name=f"drive {connection_id}",
            source_type="google_drive",
            config={"folder_id": "folder", "collection_id": CORPUS_ID},
        )
    sources = repos.corpus_file_sources_repo()
    private_collection = repos.file_corpora_repo().create(
        name="Private Drive", slug="private-drive", description=None, created_by="admin"
    )
    shared_target = {"root_id": "folder", "client_id": "client", "collection_id": CORPUS_ID}
    private_create = CreateConnectionBody(
        name="Private Drive", source_type="google_drive_documents", config=shared_target
    )
    with pytest.raises(HTTPException, match="document_source_requires_dedicated_empty_collection"):
        _create_connection_row(private_create, "private-drive", shared_target, "admin")
    assert connections.get("private-drive") is None

    connections.create(
        id="private-drive",
        name="Private Drive",
        source_type="google_drive_documents",
        config={"root_id": "folder", "client_id": "client", "collection_id": private_collection},
    )
    access = repos.document_reader_access_repo()
    assert not access.reserve_collection("private-drive", CORPUS_ID)
    assert access.reserve_collection("private-drive", private_collection)

    private_target = {"folder_id": "folder", "collection_id": private_collection}
    create = CreateConnectionBody(name="Conflict", source_type="google_drive", config=private_target)
    with pytest.raises(HTTPException, match="document_source_collection_already_bound"):
        _create_connection_row(create, "conflict", private_target, "admin")
    with pytest.raises(HTTPException, match="document_source_collection_already_bound"):
        _update_connection_under_lease(
            "conn-2", UpdateConnectionBody(config=private_target), BackgroundTasks(), {"id": "admin"}
        )
    assert connections.get("conflict") is None
    assert connections.get("conn-2")["config"]["collection_id"] == CORPUS_ID

    first = drive_sync.run_due({})
    assert (first["connections"], first["added"], first["errors"]) == (2, 3, [])
    assert drive_sync.run_due({})["connections"] == 0

    listings["conn-1"] = ["a"]
    again = drive_sync.run_due({"connection_id": "conn-1"})
    assert (again["deleted"], again["errors"]) == (1, [])
    assert sources.resolve(CORPUS_ID, "gdrive-conn-1:https://docs.google.com/document/d/b") is None
    assert sources.resolve(CORPUS_ID, "gdrive-conn-2:https://docs.google.com/document/d/c") is not None

    listings["conn-2"] = None
    failed = drive_sync.run_due({"connection_id": "conn-2"})
    assert failed["errors"][0]["slug"] == "drive conn-2"
    assert sources.resolve(CORPUS_ID, "gdrive-conn-2:https://docs.google.com/document/d/c") is not None

    _update_connection_under_lease(
        "conn-2",
        UpdateConnectionBody(config={"folder_id": "folder", "collection_id": CORPUS_ID, "schedule": "every 1h"}),
        BackgroundTasks(),
        {"id": "admin"},
    )
    stored = connections.get("conn-2")["config"]
    assert stored["schedule"] == "every 1h"
    assert stored["sync"]["last_error"] and stored["sync"]["last_run_at"]

    connections.create(id="conflict", name="Conflict", source_type="google_drive", config=private_target)

    def unexpected_loader(*args):
        pytest.fail("Drive was accessed for a Collection reserved for per-reader access")

    monkeypatch.setattr(drive_sync, "_open_loader", unexpected_loader)
    conflict = drive_sync.run_due({"connection_id": "conflict"})
    assert conflict["errors"] == [
        {"slug": "Conflict", "error": "the Collection is reserved by a document source with per-reader access"}
    ]


class _DriveLikeLoader(Loader):
    def __init__(self, *pages: Page, unreadable: tuple[str, ...] = ()) -> None:
        super().__init__(*pages)
        self.unreadable_sources = set(unreadable)


def test_a_loader_that_reports_unreadable_sources_clears_a_document_it_exported_empty_and_keeps_one_it_could_not_read(
    repos,
):
    first = "https://docs.example.com/document/d/aaa"
    second = "https://docs.example.com/document/d/bbb"
    sync_documents(
        LangChainSource(
            _DriveLikeLoader(
                Page("The zephyrine budget.", {"source": first}), Page("The quokka plan.", {"source": second})
            ),
            CORPUS_ID,
            "drive",
        ),
        CORPUS_ID,
    )
    assert _found("zephyrine")
    result = sync_documents(
        LangChainSource(
            _DriveLikeLoader(Page("", {"source": first}), Page("", {"source": second}), unreadable=(second,)),
            CORPUS_ID,
            "drive",
            guard_floor=100,
        ),
        CORPUS_ID,
    )
    assert not _found("zephyrine")
    assert _found("quokka")
    assert len(result.failed) == 1
