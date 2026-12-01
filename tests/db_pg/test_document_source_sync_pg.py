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


def test_uploaded_and_synced_documents_share_one_index_and_never_cross_a_readers_collections(
    pg_engine_at_head, monkeypatch, tmp_path
):
    import io

    import src.repositories as factory
    from app.auth.jwt import create_access_token
    from src.ingest import retrieval

    from ._parity_sweep_util import build_seeded_client

    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: None)
    monkeypatch.setattr(retrieval, "embed_query", lambda _query: None)
    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_at_head)
    admin = {"Authorization": f"Bearer {token}"}
    ids: dict[str, set[str]] = {}

    def fill(name: str, how: str) -> str:
        corpus_id = client.post("/api/collections", json={"name": name}, headers=admin).json()["id"]
        body = f"# {name}\n\nThe zebra protocol governs {how} in {name}.".encode()
        upload = client.post(
            f"/api/collections/{corpus_id}/files",
            files={"files": ("notes.md", io.BytesIO(body), "text/markdown")},
            headers=admin,
        )
        assert upload.status_code == 201, upload.text
        wiki = Wiki()
        wiki.edit(_doc("p1", body.decode()))
        assert sync_documents(wiki, corpus_id).failed == {}
        ids[corpus_id] = {upload.json()[0]["file_id"], factory.corpus_file_sources_repo().resolve(corpus_id, "p1")}
        assert len(ids[corpus_id]) == 2
        return corpus_id

    def reader(name: str, *granted: str) -> dict[str, str]:
        factory.users_repo().create(id=name, email=f"{name}@test.com", name=name)
        for corpus_id in granted:
            group = factory.user_groups_repo().create(name=f"{name}-{corpus_id}", description="t", created_by="t")
            factory.user_group_members_repo().add_member(name, group["id"], source="test")
            grant = client.post(
                "/api/admin/grants",
                json={"group_id": group["id"], "resource_type": "collection", "resource_id": corpus_id},
                headers=admin,
            )
            assert grant.status_code == 201, grant.text
        return {"Authorization": f"Bearer {create_access_token(name, f'{name}@test.com')}"}

    def found(headers: dict[str, str]) -> set[str]:
        response = client.get("/api/collections/search", params={"q": "zebra protocol", "k": 20}, headers=headers)
        assert response.status_code == 200, response.text
        return {hit["file_id"] for hit in response.json()["results"]}

    first, second = fill("Engineering", "uploads"), fill("Finance", "ledgers")

    assert found(reader("eng", first)) == ids[first]
    assert found(reader("fin", second)) == ids[second]
    assert found(reader("both", first, second)) == ids[first] | ids[second]
    assert found(reader("nobody")) == set()


def test_the_sharepoint_ingestor_keeps_writing_the_rows_it_always_wrote(repos, monkeypatch):
    import hashlib

    from connectors.sharepoint import crawler, failure_class
    from src.sharepoint_access.collection_fence import CollectionReleased

    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: None)
    connections = repos.source_connections_repo()
    connections.create(
        id="conn-1",
        name="c",
        source_type="sharepoint",
        config={"scopes": [{"source_scope_id": "folder-a", "collection_id": CORPUS_ID}]},
    )
    ingestor = crawler._Ingestor()
    files, chunks = repos.corpus_files_repo(), repos.corpus_chunks_repo()

    def put(stable_id, text, *, path="ENG/a.md", at=None):
        return ingestor.ingest(
            collection_id=CORPUS_ID,
            stable_id=stable_id,
            path=path,
            filename=path.rsplit("/", 1)[-1],
            markdown=text,
            source_sha256=hashlib.sha256(text.encode()).hexdigest(),
            modified_at=at,
        )

    first, was_new = put("graph:a", "# A\n\nfirst text")
    row = files.get(first)
    assert (was_new, row["sp_origin"], row["processing_status"]) == (True, "sharepoint", "indexed")
    assert put("graph:a", "# A\n\nfirst text") == (first, False)
    assert put("graph:a", "# A\n\nsecond text") == (first, False)
    assert "second text" in " ".join(chunks.list_text_for_file(first))

    newer, older = EARLIER + timedelta(days=1), EARLIER
    second, _ = put("graph:b", "# B\n\nnewer text", path="ENG/b.md", at=newer)
    assert put("graph:b", "# B\n\nolder text", path="ENG/b.md", at=older) == (second, False)
    assert "newer text" in " ".join(chunks.list_text_for_file(second))

    holder, _ = put("graph:c", "# C\n\nholds the path", path="ENG/c.md")
    taker, was_new = put("graph:d", "# D\n\ntakes the path", path="ENG/c.md")
    assert (taker == holder, was_new, files.get(holder)["path"]) == (True, True, "ENG/c.md")

    blank, was_new = put("graph:h", "  \n", path="ENG/h.md")
    assert (was_new, files.get(blank)["processing_status"]) == (True, "needs_review")

    def needs_review(file_id, **_):
        files.set_status(file_id, status="needs_review")
        return "needs_review"

    monkeypatch.setattr("src.ingest.runner.ingest_file", needs_review)
    third, was_new = put("graph:e", "# E\n\nneeds a look", path="ENG/e.md")
    assert (was_new, files.get(third)["processing_status"]) == (True, "needs_review")

    def reject(file_id, **_):
        files.set_status(file_id, status="rejected", detail={"reason": "bad text", "database_bound": True})
        return "rejected"

    monkeypatch.setattr("src.ingest.runner.ingest_file", reject)
    with pytest.raises(failure_class.IngestRejected, match="bad text") as raised:
        put("graph:f", "# F\n\nrejected", path="ENG/f.md")
    assert failure_class.ingest_error_class(raised.value) == failure_class.ERROR_CLASS_OTHER

    assert ingestor.delete(CORPUS_ID, "graph:a") is True
    assert (files.get(first), ingestor.delete(CORPUS_ID, "graph:a")) == (None, False)

    connections.delete("conn-1")
    with pytest.raises(CollectionReleased):
        put("graph:g", "# G\n\nafter release", path="ENG/g.md")


def test_a_changed_document_embeds_only_its_changed_chunks_and_a_model_change_embeds_all(repos, monkeypatch):
    from src.ingest.embeddings import embedding_dimension, embedding_model_name
    from src.ingest.runner import _chunk_embed_store, keeps_text_vectors

    assert keeps_text_vectors("a.md") and keeps_text_vectors("a.png")
    assert not any(keeps_text_vectors(name) for name in ("a.csv", "a.zip", "a.exe", "noext"))

    dim = embedding_dimension()
    embedded: list[str] = []

    def embed(texts):
        first = len(embedded)
        embedded.extend(texts)
        return [[float(first + i)] + [0.0] * (dim - 1) for i in range(len(texts))]

    monkeypatch.setattr("src.ingest.document.embed_texts", embed)
    body = " ".join(f"word{n:04d}" for n in range(1500))

    def page(word: str) -> str:
        return f"# Long page\n\n{body.replace('word0001', word, 1)}"

    wiki = Wiki()
    wiki.edit(_doc("p1", page("word0001")))
    sync_documents(wiki, CORPUS_ID)
    file_id = repos.corpus_file_sources_repo().resolve(CORPUS_ID, "p1")
    chunks = repos.corpus_chunks_repo()

    def scalar(sql: str):
        with chunks._engine.connect() as conn:
            return conn.execute(sa.text(sql)).all()

    def kept() -> int:
        return scalar("SELECT count(*) FROM corpus_chunk_reuse")[0][0]

    def models() -> set[str | None]:
        return {row[0] for row in scalar("SELECT embedding_model FROM corpus_chunks")}

    before = {c["text"]: c["embedding"][0] for c in chunks.list_for_file(file_id)}
    assert len(before) >= 3 and len(embedded) == len(before)
    assert models() == {embedding_model_name()}

    embedded.clear()
    wiki.edit(_doc("p1", page("wordXXXX"), modified_at=EARLIER))
    sync_documents(wiki, CORPUS_ID, "1")
    after = {c["text"]: c["embedding"][0] for c in chunks.list_for_file(file_id)}
    assert len(embedded) == 1 and "wordXXXX" in embedded[0]
    assert len(after) == len(before)
    assert sum(1 for text, mark in after.items() if before.get(text) == mark) == len(before) - 1
    assert kept() == 0

    embedded.clear()
    _chunk_embed_store(CORPUS_ID, file_id, page("wordXXXX"))
    assert embedded == []

    with chunks._engine.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_chunks SET embedding_model = NULL"))
    _chunk_embed_store(CORPUS_ID, file_id, page("wordXXXX"))
    assert len(embedded) == len(after)
    assert models() == {embedding_model_name()}

    from src.artifacts import search_models

    embedded.clear()
    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    live_text = search_models._text
    monkeypatch.setattr(
        search_models,
        "_text",
        lambda *keys: "r1" if keys == ("embeddings", "model_revision") else live_text(*keys),
    )
    wiki.edit(_doc("p1", page("wordZZZZ"), modified_at=EARLIER))
    sync_documents(wiki, CORPUS_ID, "2")
    assert len(embedded) == len(after)
    assert models() == {f"{embedding_model_name()}@r1"}
    monkeypatch.setattr(search_models, "_text", live_text)

    embedded.clear()
    monkeypatch.setattr("src.ingest.runner.embedding_reuse_identity", lambda: "another-model")
    wiki.edit(_doc("p1", page("wordYYYY"), modified_at=EARLIER))
    sync_documents(wiki, CORPUS_ID, "3")
    assert len(embedded) == len(after)
    assert models() == {"another-model"}
    assert kept() == 0

    from app.api.collections import _purge_children_and_content

    row = repos.corpus_files_repo().get(file_id)
    _purge_children_and_content(CORPUS_ID, row, new_filename="p1.md")
    assert kept() == len(after)
    _purge_children_and_content(CORPUS_ID, row, new_filename="p1.csv")
    assert kept() == 0
