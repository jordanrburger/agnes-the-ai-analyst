from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.ingest.source_sync import (
    CollectionSink,
    IncomingDocument,
    IngestIncomplete,
    IngestRejected,
    SourceChange,
    sync_documents,
)

pytestmark = pytest.mark.pg_only

CORPUS_ID = "col_wiki"
EARLIER = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def _bind_repos(engine, monkeypatch, tmp_path):
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": CORPUS_ID, "slug": "wiki", "name": "Wiki", "by": "u"},
        )
    monkeypatch.setenv("AGNES_DB_URL", str(engine.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import src.repositories as factory

    return factory


def _stub_ingest(repos, monkeypatch):
    seen: list[str] = []

    def fake_ingest_file(file_id, *, preloaded_text=None, image_count=0):
        seen.append(file_id)
        repos.corpus_files_repo().set_status(file_id, status="indexed")
        return "indexed"

    monkeypatch.setattr("src.ingest.runner.ingest_file", fake_ingest_file)
    return seen


@pytest.fixture
def repos(pg_engine_at_head, monkeypatch, tmp_path):
    return _bind_repos(pg_engine_at_head, monkeypatch, tmp_path)


@pytest.fixture
def indexed(repos, monkeypatch):
    return _stub_ingest(repos, monkeypatch)


@pytest.fixture
def migrated_repos(pg_engine, monkeypatch, tmp_path):
    from alembic import command

    from tests.db_pg.test_alembic_roundtrip import _alembic_config

    command.upgrade(_alembic_config(str(pg_engine.url)), "heads")
    return _bind_repos(pg_engine, monkeypatch, tmp_path)


@pytest.fixture
def migrated_indexed(migrated_repos, monkeypatch):
    return _stub_ingest(migrated_repos, monkeypatch)


def _doc(stable_id: str, markdown: str, **extra) -> IncomingDocument:
    return IncomingDocument(
        stable_id=stable_id,
        path=f"ENG/{stable_id}",
        filename=f"{stable_id}.md",
        markdown=markdown,
        source_url=f"https://wiki.example.com/pages/{stable_id}",
        **extra,
    )


def test_sharepoint_reader_picker_stays_available_with_legacy_sharepoint_off(
    seeded_app_both, state_backend, monkeypatch, tmp_path
):
    if state_backend != "pg":
        pytest.skip("PG-only")
    from src.repositories import file_corpora_repo, source_connections_repo

    state = tmp_path / "state"
    monkeypatch.setenv("STATE_DIR", str(state))
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "0")
    overlay = state / "instance.yaml"
    overlay.write_text("sharepoint:\n  enabled: false\ndocument_sources:\n  available_types: [sharepoint_documents]\n")
    corpora = file_corpora_repo()
    current = corpora.create(name="Original", slug="original", description=None, created_by="admin1")
    deleted = corpora.create(name="Deleted", slug="deleted", description=None, created_by="admin1")
    corpora.soft_delete(deleted)
    connections = source_connections_repo()
    connections.create(
        id="sharepoint-parent",
        name="Original SharePoint",
        source_type="sharepoint",
        config={
            "tenant_id": "abcdef12-3456-4123-9876-123456789abc",
            "scopes": [
                {
                    "source_scope_id": "confirmed-folder",
                    "display_path": "Documents / Reports",
                    "drive_id": "drive",
                    "collection_id": current,
                },
                {"source_scope_id": "removed-folder", "drive_id": "drive", "collection_id": deleted},
                {
                    "source_scope_id": "excluded-folder",
                    "drive_id": "drive",
                    "collection_id": current,
                    "anonymize": True,
                },
            ],
        },
    )
    client = seeded_app_both["client"]
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    analyst = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    path = "/api/admin/source-connections/sharepoint-parent"
    legacy_path = "/api/admin/sharepoint/connections/sharepoint-parent/scopes"
    opt_in = {"include_document_reader_folders": True}
    assert client.get(legacy_path, headers=admin).status_code == 409
    assert client.get(path, params=opt_in, headers=analyst).status_code == 403
    assert client.get(path, params=opt_in).status_code == 401
    assert "document_reader_folders" not in client.get(path, headers=admin).json()
    response = client.get(path, params=opt_in, headers=admin)
    assert response.status_code == 200, response.text
    folders = [{"source_scope_id": "confirmed-folder", "display_path": "Documents / Reports", "collection_id": current}]
    assert response.json()["document_reader_folders"] == folders
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
    assert client.get(legacy_path, headers=admin).status_code == 200
    assert client.get(path, params=opt_in, headers=admin).json()["document_reader_folders"] == folders
    overlay.write_text("sharepoint:\n  enabled: false\ndocument_sources:\n  available_types: []\n")
    assert client.get(path, params=opt_in, headers=admin).json()["document_reader_folders"] == []


def test_delegated_sharepoint_lease_requires_live_parent_scope_and_entra_binding(
    repos, indexed, pg_engine_at_head, monkeypatch
):
    from app.auth.elevation import admin_reach
    from src.db import SYSTEM_ADMIN_GROUP
    from src.ingest import document_source_config, sharepoint_document_scope
    from src.repositories.graph_pg import IngestUnresolvedDocIds
    from src.request_memo import request_memo
    from src.sharepoint_access.graph_ingest import IngestManagedDocumentScope
    from src.sharepoint_access.scope import read_scope_for_request

    policy = "original-policy"
    monkeypatch.setattr(document_source_config, "available_document_source_types", lambda: ["sharepoint_documents"])
    monkeypatch.setattr(sharepoint_document_scope, "sharepoint_document_policy_key", lambda: policy)
    users = repos.users_repo()
    users.create("u", "u@example.org", "Reader")
    users.create("other", "other@example.org", "Other reader")
    admin_group = repos.user_groups_repo().create(SYSTEM_ADMIN_GROUP, is_system=True)
    repos.user_group_members_repo().add_member("u", admin_group["id"], source="system_seed")
    assert admin_reach("u")
    original = repos.file_corpora_repo().create(
        name="Original", slug="source-folder", description=None, created_by="other"
    )
    grants = repos.resource_grants_repo()
    grant_id = grants.create(admin_group["id"], "collection", original, assigned_by="other")
    tenant = "1d4b8011-0559-4df9-8ece-2aba386d9874"
    subject = "c98ded67-c484-442d-b7d9-8cbef42241b7"
    scope_config = {"source_scope_id": "folder", "drive_id": "drive", "collection_id": original}
    parent = {"tenant_id": tenant, "scopes": [scope_config]}
    connections = repos.source_connections_repo()
    connections.create(id="original", name="Original", source_type="sharepoint", config=parent)
    connections.create(
        id="delegated",
        name="Delegated",
        source_type="sharepoint_documents",
        config={"collection_id": CORPUS_ID, "sharepoint_connection_id": "original", "source_scope_id": "folder"},
    )
    links = repos.user_external_identities_repo()
    links.link(
        user_id="u", provider_type="entra_oidc", tenant_id=tenant, subject=subject, email_at_link="u@example.org"
    )
    linked_at = links.get_by_user_id("u")["linked_at"].isoformat()
    authority = {
        "parent_connection_id": "original",
        "source_scope_id": "folder",
        "tenant_id": tenant,
        "drive_id": "drive",
        "original_collection_id": original,
        "scope_config": scope_config,
        "policy_key": policy,
        "linked_at": linked_at,
    }
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("delegated", CORPUS_ID)
    assert access.set_reader("delegated", "u", CORPUS_ID, subject, authority=authority)
    assert access.configured_authority("delegated", "u") == authority
    file = CollectionSink(managed_connection_id="delegated").ingest(CORPUS_ID, _doc("record", "Protected table"))
    assert indexed == [file.file_id]
    revision = repos.corpus_files_repo().get(file.file_id)["sha256"]
    refresh = access.begin_refresh("delegated", "u", subject)
    assert refresh and refresh.authority == authority
    assert access.publish(
        refresh, {file.file_id: revision}, "cursor", verified_at=refresh.started_at, lifetime=timedelta(minutes=5)
    )
    assert access.visible_file_ids("delegated", "u") == {file.file_id}
    scoped = read_scope_for_request({"id": "u", "email": "u@example.org"}).narrowed([CORPUS_ID])
    assert scoped.managed_snapshot_complete(CORPUS_ID)
    assert scoped.sp_allows_file(file.file_id)
    other_group = repos.user_groups_repo().create("Second reader")
    repos.user_group_members_repo().add_member("other", other_group["id"], source="admin")
    grants.create(other_group["id"], "collection", CORPUS_ID, assigned_by="u")
    other_scope = read_scope_for_request({"id": "other", "email": "other@example.org"}).narrowed([CORPUS_ID])
    assert other_scope.can_read_corpus(CORPUS_ID)
    assert not other_scope.sp_allows_file(file.file_id)
    other_subject = "3e1b759b-aa90-42f8-9aca-a15e1dd383c4"
    links.link(
        user_id="other",
        provider_type="entra_oidc",
        tenant_id=tenant,
        subject=other_subject,
        email_at_link="other@example.org",
    )
    other_authority = {**authority, "linked_at": links.get_by_user_id("other")["linked_at"].isoformat()}
    assert access.set_reader("delegated", "other", CORPUS_ID, other_subject, authority=other_authority)
    other_file = CollectionSink(managed_connection_id="delegated").ingest(CORPUS_ID, _doc("other", "Other table"))
    other_revision = repos.corpus_files_repo().get(other_file.file_id)["sha256"]
    other_refresh = access.begin_refresh("delegated", "other", other_subject)
    assert other_refresh is not None
    assert access.publish(
        other_refresh,
        {other_file.file_id: other_revision},
        None,
        verified_at=other_refresh.started_at,
        lifetime=timedelta(minutes=5),
    )
    assert not scoped.sp_allows_file(other_file.file_id)
    assert other_scope.sp_allows_file(other_file.file_id)
    assert not other_scope.sp_allows_file(file.file_id)
    source_doc = repos.corpus_file_sources_repo().get(file.file_id)["source_doc_id"]
    with pytest.raises(IngestManagedDocumentScope):
        repos.graph_repo().ingest_batch(documents=[{"corpus_id": CORPUS_ID, "doc_id": source_doc}])
    with pytest.raises(IngestUnresolvedDocIds):
        repos.graph_repo().ingest_batch(full_documents=[source_doc])

    with request_memo():
        assert scoped.sp_allows_file(file.file_id)
        assert grants.delete(grant_id)
        assert not scoped.managed_snapshot_complete(CORPUS_ID)
        assert not scoped.sp_allows_file(file.file_id)
        assert access.reader_status("delegated", "u")["status"] == "expired"
        assert not access.visible_file_ids("delegated", "u")
    grants.create(admin_group["id"], "collection", original, assigned_by="other")
    assert scoped.sp_allows_file(file.file_id)

    connections.update("original", config={**parent, "scopes": [{**scope_config, "rel_root": "worker hint"}]})
    assert scoped.managed_snapshot_complete(CORPUS_ID)
    connections.update("original", config={**parent, "scopes": [{**scope_config, "anonymize": True}]})
    assert not scoped.sp_allows_file(file.file_id)
    assert access.begin_refresh("delegated", "u", subject) is None
    connections.update("original", config=parent)
    assert scoped.sp_allows_file(file.file_id)

    policy = "changed-purview-policy"
    assert not scoped.managed_snapshot_complete(CORPUS_ID)
    assert not access.visible_file_ids("delegated", "u")
    policy = authority["policy_key"]
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE user_external_identities SET linked_at = linked_at + interval '1 second' WHERE user_id = 'u'"
            )
        )
    assert not scoped.sp_allows_file(file.file_id)
    assert access.begin_refresh("delegated", "u", subject) is None
    assert access.reader_status("delegated", "u")["status"] == "expired"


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


def test_confluence_service_worker_preserves_index_until_a_complete_inventory_confirms_removal(repos, monkeypatch):
    import httpx
    from cryptography.fernet import Fernet

    from connectors.confluence import service
    from src.ingest.embeddings import embedding_dimension
    from src.ingest.scheduled_document_sync import run_due

    connection = "pilot-confluence"
    site = "https://example.atlassian.net"
    cloud_id = "179aa77c-b135-4102-a47e-9fcd73bb3daa"
    space_path = "/wiki/api/v2/spaces/8401"
    pages_path = f"{space_path}/pages"
    gateway = f"/ex/confluence/{cloud_id}"
    stable_prefix = f"confluence-service:{connection}:example.atlassian.net:page:"
    stable_ids = [f"{stable_prefix}{id_}" for id_ in ("720", "591")]
    landing_id = "317"
    vector = [1.0] + [0.0] * (embedding_dimension() - 1)
    monkeypatch.setattr("src.ingest.document.embed_texts", lambda texts: [vector for _ in texts])
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    connection_repo = repos.source_connections_repo()
    connection_repo.create(
        id=connection,
        name="Confluence worker pilot",
        source_type="confluence_service",
        config={
            "site_url": site,
            "cloud_id": cloud_id,
            "space_id": "8401",
            "service_account_email": "indexer@example.com",
            "collection_id": CORPUS_ID,
            "schedule": "every 1h",
        },
    )
    repos.connection_secrets_repo().upsert(connection, "fixture-token")
    site_status = 200
    inventory = {None: (200, [landing_id, "720"], "next"), "next": (200, ["591"], None)}
    blank_pages = {landing_id}
    unavailable_pages: set[str] = set()
    revised_pages: set[str] = set()
    reads: list[str] = []

    def page(id_):
        content = "<p><br></p>" if id_ in blank_pages else f"<p>Pilot index marker for runbook {id_}</p>"
        revision = timedelta(hours=1) if id_ in revised_pages else timedelta()
        return {
            "id": id_,
            "spaceId": "8401",
            "status": "current",
            "title": f"Runbook {id_}",
            "version": {"number": 2 if revision else 1, "createdAt": (EARLIER + revision).isoformat()},
            "body": {"storage": {"value": content}},
        }

    def upstream(request):
        if request.url.host == "example.atlassian.net":
            assert request.url.path == "/_edge/tenant_info"
            assert "authorization" not in request.headers
            return httpx.Response(200, json={"cloudId": cloud_id})
        assert request.url.host == "api.atlassian.com"
        assert request.url.path.startswith(gateway + "/")
        path = request.url.path.removeprefix(gateway)
        if path == space_path:
            return httpx.Response(site_status, json={"id": "8401", "status": "current"})
        if path == pages_path:
            status, ids, cursor = inventory[request.url.params.get("cursor")]
            headers = {"Link": f'<{pages_path}?cursor={cursor}>; rel="next"'} if cursor else {}
            return httpx.Response(status, json={"results": [page(id_) for id_ in ids]}, headers=headers)
        page_id = path.removeprefix("/wiki/api/v2/pages/")
        assert page_id.isdecimal(), path
        reads.append(page_id)
        if page_id in unavailable_pages:
            return httpx.Response(503)
        return httpx.Response(200, json=page(page_id))

    monkeypatch.setattr(service, "SSRFGuardTransport", lambda **_: httpx.MockTransport(upstream))
    sources = repos.corpus_file_sources_repo()
    chunks = repos.corpus_chunks_repo()
    files = repos.corpus_files_repo()
    assert run_due(None) == {
        "added": 2,
        "updated": 0,
        "unchanged": 0,
        "deleted": 0,
        "failed": 0,
        "deferred": 0,
        "connections": 1,
        "errors": [],
    }
    primary, secondary = [sources.resolve(CORPUS_ID, stable_id) for stable_id in stable_ids]
    assert primary and secondary and primary != secondary
    assert sources.resolve(CORPUS_ID, f"{stable_prefix}{landing_id}") is None
    assert sources.get(primary)["source_url"] == f"{site}/wiki/pages/viewpage.action?pageId=720"
    assert files.get(primary)["processing_status"] == "indexed"
    assert chunks.list_for_file(primary)[0]["embedding"] == vector
    assert "Pilot index marker for runbook 720" in " ".join(chunks.list_text_for_file(primary))
    assert run_due(None)["connections"] == 0

    payload = {"connection_id": connection}
    reads.clear()
    replay = run_due(payload)
    assert set(reads) == {landing_id}
    assert (
        replay["added"],
        replay["updated"],
        replay["unchanged"],
        replay["deleted"],
        replay["failed"],
        replay["errors"],
    ) == (
        0,
        0,
        2,
        0,
        0,
        [],
    )
    files.set_status(primary, status="rejected")
    chunks.delete_for_file(primary)
    reads.clear()
    recovered = run_due(payload)
    assert (recovered["failed"], recovered["updated"], recovered["unchanged"]) == (0, 1, 1)
    assert set(reads) == {"720", landing_id}
    assert files.get(primary)["processing_status"] == "indexed"
    assert "Pilot index marker for runbook 720" in " ".join(chunks.list_text_for_file(primary))

    for permission_status, page_inventory, detail in (
        (403, inventory, "returned 403"),
        (200, {None: (200, ["591"], "next"), "next": (503, [], None)}, "returned 503"),
        (200, {None: (200, ["591"], "next"), "next": (200, ["591"], None)}, "more than once"),
    ):
        site_status, inventory = permission_status, page_inventory
        refused = run_due(payload)
        assert refused["deleted"] == 0
        assert detail in refused["errors"][0]["error"]
        assert [sources.resolve(CORPUS_ID, stable_id) for stable_id in stable_ids] == [primary, secondary]
        assert files.get(primary)["processing_status"] == "indexed"

    inventory = {None: (200, [landing_id, "720"], None)}
    unavailable_pages.add("720")
    revised_pages.add("720")
    partial = run_due(payload)
    assert (partial["deleted"], partial["failed"]) == (0, 1)
    assert "1 previously indexed page pending" in partial["errors"][0]["error"]
    assert [sources.resolve(CORPUS_ID, stable_id) for stable_id in stable_ids] == [primary, secondary]

    unavailable_pages.clear()
    blank_pages.add("720")
    removed = run_due(payload)
    assert (removed["deleted"], removed["failed"], removed["errors"]) == (2, 0, [])
    assert [sources.resolve(CORPUS_ID, stable_id) for stable_id in stable_ids] == [None, None]
    assert chunks.list_for_file(primary) == []
    assert chunks.list_for_file(secondary) == []

    original = [str(page_id) for page_id in range(801, 811)]
    new = [str(page_id) for page_id in range(811, 815)]
    inventory = {None: (200, original, None)}
    assert run_due(payload)["added"] == 10
    inventory = {None: (200, [*original[:4], *new], None)}
    for _ in range(2):
        guarded = run_due(payload)
        assert (guarded["deleted"], guarded["added"]) == (0, 0)
        assert "6 of 10 indexed pages would be removed" in guarded["errors"][0]["error"]
        assert sources.stable_ids(CORPUS_ID, stable_prefix) == {f"{stable_prefix}{page_id}" for page_id in original}
    confirmed = run_due({**payload, "force": True})
    assert (confirmed["deleted"], confirmed["added"], confirmed["errors"]) == (6, 4, [])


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


def test_reader_publication_is_revision_bound_and_cannot_reopen_revoked_access(
    repos, indexed, pg_engine_at_head, monkeypatch, tmp_path
):
    import hashlib
    import json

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
    assert readers.reservation_for(CORPUS_ID) == "source"
    assert not readers.reserve_collection("source", CORPUS_ID)

    wiki = Wiki()
    wiki.edit(_doc("first", "One"))
    wiki.edit(_doc("second", "Two"))
    assert sync_documents(wiki, CORPUS_ID, sink=CollectionSink(managed_connection_id="source")).failed == {}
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

    from fastapi import HTTPException

    from app.api.collections import _readable_file_or_404
    from src.ingest import retrieval
    from src.ingest.embeddings import embedding_dimension
    from src.search import ontology_map
    from src.semantic.document_validation import SPEC_VERSION
    from src.sharepoint_access.scope import read_scope_for_request

    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text("features:\n  ontology_query_map: true\n", encoding="utf-8")
    monkeypatch.setenv("STATE_DIR", str(state))
    monkeypatch.setattr(ontology_map, "_cache", {"at": 0.0, "value": None})
    ontology = {
        "semantic_model": [
            {
                "name": "reader-vocabulary",
                "datasets": [{"name": "dissimilar", "source": "ontology_node_type:dissimilar"}],
                "custom_extensions": [
                    {
                        "vendor_name": "AGNES",
                        "data": {"glossary": [{"term": "dissimilar", "see_also": ["alternate terminology"]}]},
                    }
                ],
            }
        ]
    }
    document = json.dumps(ontology)
    model = repos.semantic_model_repo().upsert(
        id="reader-vocabulary",
        slug="reader-vocabulary",
        name="Reader vocabulary",
        description=None,
        document=document,
        document_json=ontology,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(document.encode()).hexdigest(),
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    group = repos.user_groups_repo().create(name="Vocabulary readers", created_by="first")
    repos.user_group_members_repo().add_member("first", group["id"], source="test")
    repos.resource_grants_repo().create(group["id"], "semantic_model", model["id"], assigned_by="first")

    vector = [1.0] + [0.0] * (embedding_dimension() - 1)
    embedding_requests: list[str] = []

    def embed(query: str) -> list[float]:
        embedding_requests.append(query)
        return vector

    monkeypatch.setattr(retrieval, "embed_query", embed)
    chunks = repos.corpus_chunks_repo()
    chunks.add_many(
        [
            {
                "corpus_id": CORPUS_ID,
                "file_id": file_id,
                "ordinal": 0,
                "text": "common facts",
                "embedding": vector,
            }
            for file_id in indexed
        ]
    )
    from src.source_access.principal import with_read_actor

    query = "dissimilar vocabulary"
    ordinary_query = "common dissimilar"
    for user, email, allowed, denied, terms in (
        ("first", "a@example.org", first_file, second_file, ["alternate terminology"]),
        ("second", "b@example.org", second_file, first_file, []),
    ):
        from dataclasses import replace

        scope = replace(
            read_scope_for_request({"id": user, "email": email}).narrowed([CORPUS_ID]),
            known_readable=frozenset({CORPUS_ID}),
        )
        assert scope.sp_allows_file(allowed)
        assert not scope.sp_allows_file(denied)
        allowed_chunk = chunks.list_for_file(allowed)[0]["id"]
        denied_chunk = chunks.list_for_file(denied)[0]["id"]
        window = chunks.chunk_window(scope, CORPUS_ID, allowed, revisions[allowed], allowed_chunk)
        assert [p["text"] for p in window] == ["common facts"]
        assert chunks.chunk_window(scope, CORPUS_ID, denied, revisions[denied], denied_chunk) == []
        assert {row["file_id"] for row in chunks.search_candidates(scope, "common", limit=20)} == {allowed}
        assert retrieval.search_with_meta(scope, query)["results"] == []
        assert embedding_requests == []
        pilot_search = retrieval.search_with_meta(scope, query, document_pilot=True)
        assert {hit["file_id"] for hit in pilot_search["results"]} == {allowed}
        assert pilot_search.get("ontology_terms", []) == terms
        assert embedding_requests == [" ".join([query, *terms])]
        embedding_requests.clear()
        ordinary_search = retrieval.search_with_meta(scope, ordinary_query)
        assert {hit["file_id"] for hit in ordinary_search["results"]} == {allowed}
        assert ordinary_search.get("ontology_terms", []) == terms
        assert embedding_requests == [ordinary_query]
        embedding_requests.clear()
        managed_only = replace(scope, sp_enforced=False)
        assert files.count_under_folder(CORPUS_ID, "ENG", cap=10, scope=managed_only) == 1
        assert files.count_by_corpus(managed_only) == {CORPUS_ID: 1}
        assert {row["id"] for row in files.match_filenames(managed_only, [".md"], extra_file_ids=[denied])} == {allowed}
        impersonating = replace(
            managed_only, principal=with_read_actor({"id": user, "email": email}, actor_user_id="admin", via="view_as")
        )
        assert not impersonating.sp_allows_file(allowed)
        assert files.count_by_corpus(impersonating) == {}
        assert files.match_filenames(impersonating, [".md"], extra_file_ids=[allowed]) == []

    def revoked_while_ranking(query, ranked, k):
        readers.revoke("source", "second")
        return ranked[:k]

    with monkeypatch.context() as context:
        context.setattr(retrieval, "_rerank_document_passages", revoked_while_ranking)
        assert retrieval.search_with_meta(scope, "dissimilar vocabulary", document_pilot=True)["results"] == []
    assert publish(readers.begin_refresh("source", "second", "subject-two"), [second_file])

    source_details = retrieval.source_details_for_files

    def revoked_before_citation(scope, file_ids):
        readers.revoke("source", "second")
        return source_details(scope, file_ids)

    broad = replace(scope, narrow_to=None)
    assert retrieval.search_with_meta(broad, "common")["results"]
    with monkeypatch.context() as context:
        context.setattr(retrieval, "source_details_for_files", revoked_before_citation)
        assert retrieval.search_with_meta(broad, "common")["results"] == []
    assert publish(readers.begin_refresh("source", "second", "subject-two"), [second_file])

    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE file_corpora SET created_by = 'first' WHERE id = :id"), {"id": CORPUS_ID})
    first_reader = {"id": "first", "email": "a@example.org"}
    assert _readable_file_or_404(CORPUS_ID, first_file, first_reader)["id"] == first_file
    with pytest.raises(HTTPException, match="file_not_found"):
        _readable_file_or_404(CORPUS_ID, second_file, first_reader)

    first = readers.begin_refresh("source", "first", "subject-one")
    assert first.cursor == "cursor"
    assert readers.visible_file_ids("source", "first") == set()
    readers.revoke("source", "first")
    assert not readers.save_preparation_progress(first, "stale projection")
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
    assert readers.reservation_for(CORPUS_ID) == "source"
    assert readers.visible_file_ids("source", "first") == set()


def test_managed_worker_indexes_only_the_current_reader_snapshot(repos, indexed, monkeypatch, pg_engine_at_head):
    import json
    from dataclasses import replace
    from random import Random

    from cryptography.fernet import Fernet

    from src.ingest import managed_document_sync
    from src.sharepoint_access.scope import read_scope_for_request

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    config = {"collection_id": CORPUS_ID, "client_id": "client", "root_id": "folder"}
    monkeypatch.setattr(managed_document_sync, "available_document_source_types", lambda: ["google_drive_documents"])

    repos.source_connections_repo().create(
        id="managed", name="Managed", source_type="google_drive_documents", config=config
    )
    repo = repos.document_reader_access_repo()
    assert repo.reserve_collection("managed", CORPUS_ID)
    vault = repos.system_secrets_repo()
    for user in ("u", "other"):
        repos.users_repo().create(user, f"{user}@example.org", user)
        assert repo.set_reader("managed", user, CORPUS_ID, f"upstream-{user}")
        vault.upsert(
            managed_document_sync.reader_secret_name("managed", user),
            json.dumps(
                {
                    "subject": f"upstream-{user}",
                    "binding": managed_document_sync.connection_binding("google_drive_documents", config),
                    "credential": {"client_secret": "fixture", "refresh_token": "fixture"},
                }
            ),
        )

    downloaded = []
    revalidated = []
    random = Random(8267)
    names = ["".join(map(chr, random.sample(range(0x4E00, 0x9FFF), 240))) for _ in range(14)]
    prefix = "ENG/Quarterly/"
    paths = {"shared-name": f"{prefix}../shared-name", "deep-name": prefix + "/".join(names)}
    assert len(paths["deep-name"].encode()) > 9_000

    class Provider:
        def __init__(self, subject, progress, profile):
            self.subject = subject
            self.fingerprint = f"provider-revision-one:{progress.preparation_profile(profile)}"
            self.cached = progress.previous.reusable()

        def changes(self, cursor):
            assert cursor in (None, "upstream-checkpoint")
            for stable_id in paths:
                known = self.cached.get(stable_id)
                if known is None or known.fingerprint != self.fingerprint:
                    yield SourceChange(stable_id, fingerprint=self.fingerprint)

        def download(self, stable_id):
            downloaded.append((self.subject, stable_id))
            return replace(_doc(stable_id, f"# Projection for {self.subject}"), path=paths[stable_id])

        def completed_checkpoint(self):
            return "upstream-checkpoint", dict.fromkeys(paths, self.fingerprint)

        def validate_cached(self, stable_id):
            revalidated.append((self.subject, stable_id))

    def documents(connection_id, config, secret, progress):
        assert connection_id == "managed"
        assert config.root_id == "folder"
        yield from managed_document_sync._provider_documents(
            Provider(secret.subject, progress, config.preparation_profile), progress
        )

    monkeypatch.setattr(managed_document_sync, "_documents", documents)
    project = managed_document_sync._project
    profile = managed_document_sync._SnapshotProgress.preparation_profile
    with monkeypatch.context() as previous_projection:
        previous_projection.setattr(
            managed_document_sync,
            "_project",
            lambda connection, reader, document: project(
                connection, reader, replace(document, path=document.path.rsplit("/", 1)[-1])
            ),
        )
        previous_projection.setattr(
            managed_document_sync._SnapshotProgress,
            "preparation_profile",
            lambda progress, name: (
                profile(progress, name).removesuffix(":folder-path-v2").removesuffix(":folder-path-v1")
            ),
        )
        for user in ("u", "other"):
            assert managed_document_sync.run_document_reader_refresh("managed", user) == {
                "status": "ready",
                "indexed": 2,
            }
    my_file, my_deep, other_file, other_deep = indexed
    files = repos.corpus_files_repo()
    flat_paths = {file_id: files.get(file_id)["path"] for file_id in indexed}
    assert all("/" not in path for path in flat_paths.values())
    with pg_engine_at_head.connect() as conn:
        stored = conn.execute(sa.text("SELECT cursor FROM document_reader_access WHERE connection_id = 'managed'"))
        checkpoints = [managed_document_sync._Checkpoint.model_validate_json(cursor) for cursor in stored.scalars()]
        with pytest.raises(sa.exc.DatabaseError, match="index row (size|requires)"), conn.begin_nested():
            conn.execute(
                sa.text("UPDATE corpus_files SET path = :path WHERE id = :file_id"),
                {"path": paths["deep-name"], "file_id": my_deep},
            )
    assert len(checkpoints) == 2
    assert all(
        checkpoint.cursor == "upstream-checkpoint" and checkpoint.documents.keys() == paths.keys()
        for checkpoint in checkpoints
    )
    mine = read_scope_for_request({"id": "u", "email": "u@example.org"})
    assert mine.managed_snapshot_complete(CORPUS_ID)
    assert mine.sp_allows_file(my_file)
    assert not mine.sp_allows_file(other_file)
    chunks = repos.corpus_chunks_repo()
    chunks.add_many(
        [{"corpus_id": CORPUS_ID, "file_id": file_id, "ordinal": 0, "text": "quarterly facts"} for file_id in indexed]
    )
    assert chunks.search_candidates(mine, "quarterly", limit=20, path_prefix=prefix) == []
    for user in ("u", "other"):
        assert managed_document_sync.run_document_reader_refresh("managed", user) == {"status": "ready", "indexed": 2}
    assert indexed == [my_file, my_deep, other_file, other_deep]
    assert all(files.get(file_id)["path"] == f"{prefix}．．/{flat_paths[file_id]}" for file_id in (my_file, other_file))
    deep_prefix = f"{prefix}{names[0]}/"
    deep_paths = [files.get(file_id)["path"] for file_id in (my_deep, other_deep)]
    assert all(path.startswith(deep_prefix) and len(path.encode()) <= 2_048 for path in deep_paths)
    assert [path.rsplit("~", 1)[-1] for path in deep_paths] == [
        flat_paths[file_id].rsplit("~", 1)[-1] for file_id in (my_deep, other_deep)
    ]
    assert all(len(path.rsplit("/", 1)[-1].encode()) < len(flat_paths[my_deep].encode()) for path in deep_paths)
    assert {row["file_id"] for row in chunks.search_candidates(mine, "quarterly", limit=20, path_prefix=prefix)} == {
        my_file,
        my_deep,
    }
    assert {
        row["file_id"] for row in chunks.search_by_filename(mine, ["deep-name"], limit=20, path_prefix=deep_prefix)
    } == {my_deep}
    assert repo.visible_file_ids("managed", "other") == {other_file, other_deep}
    assert managed_document_sync.run_document_reader_refresh("managed", "u") == {"status": "ready", "indexed": 2}
    assert downloaded == [
        (f"upstream-{user}", stable_id) for user in ("u", "other", "u", "other") for stable_id in paths
    ]
    assert sorted(revalidated) == [("upstream-u", "deep-name"), ("upstream-u", "shared-name")]
    assert repo.visible_file_ids("managed", "u") == {my_file, my_deep}

    replacement = json.dumps(
        {
            "subject": "upstream-u",
            "binding": managed_document_sync.connection_binding("google_drive_documents", config),
            "credential": {"client_secret": "fixture", "refresh_token": "rotated"},
        }
    )
    vault.upsert(managed_document_sync.reader_secret_name("managed", "u"), replacement)
    assert not mine.sp_allows_file(my_file)
    assert not mine.managed_snapshot_complete(CORPUS_ID)
    assert repo.reader_status("managed", "u")["status"] == "expired"
    assert repo.visible_file_ids("managed", "other") == {other_file, other_deep}

    def interrupted(connection_id, config, secret, _progress):
        yield _doc("shared-name", "# A partially refreshed projection")
        raise OSError("provider page failed")

    monkeypatch.setattr(managed_document_sync, "_documents", interrupted)
    with pytest.raises(managed_document_sync.ManagedDocumentSyncError, match="could not be verified"):
        managed_document_sync.run_document_reader_refresh("managed", "u")
    assert repo.reader_status("managed", "u")["status"] == "awaiting_refresh"
    assert not mine.sp_allows_file(my_file)
    assert repo.visible_file_ids("managed", "other") == {other_file, other_deep}


def test_sharepoint_reader_proves_the_bound_tenant_before_rotating_or_publishing(repos, monkeypatch, tmp_path):
    import hashlib
    import io
    import json
    from urllib.parse import parse_qs

    import httpx
    from cryptography.fernet import Fernet
    from fastapi import HTTPException

    from app.api import admin_source_connections as admin
    from src.ingest import managed_document_sync as worker
    from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document
    from src.ingest.exhaustive import ExhaustiveQuery
    from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections
    from src.sharepoint_access.scope import read_scope_for_request

    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text("document_sources:\n  available_types: [sharepoint_documents]\n")
    monkeypatch.setenv("STATE_DIR", str(state))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())

    tenant = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    reader = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    client_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    wrong = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    site = "example.sharepoint.com"
    drive = "b!fixture"
    folder = "confirmed-folder"
    repos.users_repo().create("u", "u@example.org", "Reader")
    repos.user_external_identities_repo().link(
        user_id="u", provider_type="entra_oidc", tenant_id=tenant, subject=reader, email_at_link="u@example.org"
    )
    original = repos.file_corpora_repo().create(name="Original", slug="original", description=None, created_by="u")
    sources = repos.source_connections_repo()
    sources.create(
        id="sharepoint-parent",
        name="Original SharePoint source",
        source_type="sharepoint",
        config={
            "tenant_id": tenant,
            "client_id": client_id,
            "scopes": [{"source_scope_id": folder, "drive_id": drive, "collection_id": original}],
        },
    )
    sources.create(
        id="sharepoint-managed",
        name="Managed SharePoint source",
        source_type="sharepoint_documents",
        config={
            "collection_id": CORPUS_ID,
            "sharepoint_connection_id": "sharepoint-parent",
            "source_scope_id": folder,
            "site_host": site,
            "client_id": client_id,
        },
    )
    credential = {"client_secret": "synthetic-app-secret", "refresh_token": "synthetic-reader-seed"}
    secret_name = worker.reader_secret_name("sharepoint-managed", "u")
    vault = repos.system_secrets_repo()
    access = repos.document_reader_access_repo()
    with pytest.raises(HTTPException, match="document_reader_identity_mismatch") as refusal:
        admin.set_document_reader(
            "sharepoint-managed", "u", admin.DocumentReaderCredential(subject=wrong, credential=credential), {"id": "u"}
        )
    assert refusal.value.status_code == 409
    assert access.reservation_for(CORPUS_ID) is None and not vault.has(secret_name)
    admin.set_document_reader(
        "sharepoint-managed",
        "u",
        admin.DocumentReaderCredential(subject=reader.upper(), credential=credential),
        {"id": "u"},
    )
    assert json.loads(vault.get(secret_name))["subject"] == reader
    assert (access.configured_authority("sharepoint-managed", "u") or {})["tenant_id"] == tenant
    organization = wrong
    requests = []

    workbook = pytest.importorskip("openpyxl").Workbook()
    sheet = workbook.active
    sheet.title = "Ledger"
    sheet.append(["Invoice ID", "Amount", "Currency"])
    sheet.append(["00047", 10.2, "CZK"])
    sheet.append(["00048", 0.03, "CZK"])
    stream = io.BytesIO()
    workbook.save(stream)
    content = stream.getvalue()

    def folder_item(item_id, parent_id=None):
        result = {
            "id": item_id,
            "name": item_id,
            "eTag": f'"{{{item_id}}},1"',
            "lastModifiedDateTime": "2026-11-01T10:00:00Z",
            "webUrl": f"https://{site}/sites/records/documents/{item_id}",
            "sharepointIds": {"tenantId": tenant, "siteUrl": f"https://{site}/sites/records"},
            "folder": {},
        }
        if parent_id is None:
            result["root"] = {}
        else:
            result["parentReference"] = {"driveId": drive, "id": parent_id}
        return result

    def ledger_item():
        result = folder_item("ledger", folder)
        del result["folder"]
        result.update(
            name="Ledger.xlsx",
            size=len(content),
            webUrl=f"https://{site}/sites/records/documents/Ledger.xlsx",
            file={"mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
        )
        return result

    def microsoft(request):
        host, path = request.url.host, request.url.path
        requests.append((host, path))
        if host == "login.microsoftonline.com":
            assert path == f"/{tenant}/oauth2/v2.0/token"
            assert "authorization" not in request.headers
            form = parse_qs(request.content.decode())
            assert form == {
                "grant_type": ["refresh_token"],
                "client_id": [client_id],
                "client_secret": [credential["client_secret"]],
                "refresh_token": [credential["refresh_token"]],
                "scope": [
                    "https://graph.microsoft.com/Files.Read https://graph.microsoft.com/User.Read offline_access"
                ],
            }
            return httpx.Response(
                200,
                json={"token_type": "Bearer", "access_token": "synthetic-bearer", "refresh_token": "synthetic-rotated"},
            )
        assert host == "graph.microsoft.com" and request.headers["Authorization"] == "Bearer synthetic-bearer"
        if path == "/v1.0/me":
            return httpx.Response(200, json={"id": reader})
        if path == "/v1.0/organization":
            return httpx.Response(200, json={"value": [{"id": organization}]})
        prefix = f"/v1.0/drives/{drive}/items/"
        assert path.startswith(prefix)
        item, _, action = path.removeprefix(prefix).partition("/")
        if action == "content":
            assert item == "ledger"
            return httpx.Response(200, content=content)
        if action == "children":
            return httpx.Response(
                200, json={"value": [folder_item(folder, "root")] if item == "root" else [ledger_item()]}
            )
        if item == "ledger":
            return httpx.Response(200, json=ledger_item())
        return httpx.Response(200, json=folder_item(item, "root" if item == folder else None))

    def mocked_client(*, https_only, follow_redirects, headers=None):
        assert https_only and not follow_redirects
        return httpx.Client(transport=httpx.MockTransport(microsoft), headers=headers, follow_redirects=False)

    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", mocked_client)
    with pytest.raises(worker.ManagedDocumentSyncError, match="SharePoint reader authorization could not be verified"):
        worker.run_document_reader_refresh("sharepoint-managed", "u")
    assert requests == [
        ("login.microsoftonline.com", f"/{tenant}/oauth2/v2.0/token"),
        ("graph.microsoft.com", "/v1.0/me"),
        ("graph.microsoft.com", "/v1.0/organization"),
    ]
    assert json.loads(vault.get(secret_name))["credential"] == credential
    assert access.reader_status("sharepoint-managed", "u")["status"] == "awaiting_refresh"
    organization = tenant
    assert worker.run_document_reader_refresh("sharepoint-managed", "u") == {"status": "ready", "indexed": 1}
    assert json.loads(vault.get(secret_name))["credential"] == {**credential, "refresh_token": "synthetic-rotated"}
    assert access.reader_status("sharepoint-managed", "u")["status"] == "ready"
    principal = {"id": "u", "email": "u@example.org"}
    scope = read_scope_for_request(principal)
    assert scope.managed_snapshot_complete(CORPUS_ID)
    (file_id,) = access.visible_file_ids("sharepoint-managed", "u")
    assert scope.sp_allows_file(file_id)
    query = ExhaustiveQuery("sum", "ledger", "invoice_id", "amount", "CZK", unit_field="currency")
    result = run_exhaustive_for_collections(principal, [CORPUS_ID], query, managed_only=True)
    assert result.status == "complete" and result.total == "10.23"
    assert [item.values[0] for item in result.items] == ["00047", "00048"]
    citation = result.items[0].citations[0]
    assert (citation.file_id, citation.sheet, citation.cells, citation.source_sha256) == (
        file_id,
        "Ledger",
        ("A2", "B2", "C2"),
        hashlib.sha256(content).hexdigest(),
    )

    reference = repos.file_corpora_repo().create(name="Reference", slug="reference", description=None, created_by="u")
    sources.create(id="drive-reference", name="Drive reference", source_type="google_drive_documents", config={})
    assert access.reserve_collection("drive-reference", reference)
    assert access.set_reader("drive-reference", "u", reference, "drive-subject")
    table = "```agnes-evidence-v1 currency_names\ncurrency,name\nCZK,Czech koruna\n```"
    ref = CollectionSink(managed_connection_id="drive-reference").ingest(reference, _doc("currencies", table))
    refresh = access.begin_refresh("drive-reference", "u", "drive-subject")
    assert refresh is not None
    ref_sha = repos.corpus_files_repo().get(ref.file_id)["sha256"]
    assert access.publish(
        refresh, {ref.file_id: ref_sha}, None, verified_at=refresh.started_at, lifetime=timedelta(minutes=5)
    )
    relation = ExhaustiveQuery(
        "join", "ledger", "invoice_id", "currency", join_table="currency_names", join_key="currency", join_field="name"
    )
    for managed_only in (False, True):
        legacy = run_exhaustive_for_collections(principal, [CORPUS_ID, reference], relation, managed_only=managed_only)
        assert (legacy.status, legacy.reason, legacy.items) == ("incomplete", "unsupported_document", ())
    path = tmp_path / "currency_names.md"
    path.write_text(table, encoding="utf-8")
    prepared = preparation_with_table_evidence(prepare_document)(path, "text/markdown")
    assert prepared.table_evidence is not None
    access.set_workbook_evidence("drive-reference", ref.file_id, ref_sha, prepared.table_evidence.model_dump_json())
    joined = run_exhaustive_for_collections(principal, [CORPUS_ID, reference], relation, managed_only=True)
    assert joined.status == "complete" and [item.values for item in joined.items] == [
        ("00047", "Czech koruna"),
        ("00048", "Czech koruna"),
    ]
    assert {item.file_id for item in joined.items[0].citations} == {file_id, ref.file_id}

    assert repos.user_external_identities_repo().unlink("u")
    assert not scope.sp_allows_file(file_id)
    assert scope.sp_allows_file(ref.file_id)
    withheld = run_exhaustive_for_collections(principal, [CORPUS_ID], query, managed_only=True)
    assert withheld.status == "incomplete" and withheld.reason == "scope_unavailable" and withheld.items == ()
    withheld_join = run_exhaustive_for_collections(principal, [CORPUS_ID, reference], relation, managed_only=True)
    assert withheld_join.status == "incomplete" and withheld_join.items == ()


@pytest.mark.parametrize("raw_csv", [False, True], ids=["raw-xlsx", "raw-csv"])
def test_managed_drive_workbooks_keep_exact_cells_through_refresh_and_revocation(repos, indexed, monkeypatch, raw_csv):
    import hashlib
    import io
    import json

    import httpx
    from cryptography.fernet import Fernet

    from src.ingest import managed_document_sync as sync
    from src.ingest.exhaustive import ExhaustiveQuery
    from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections
    from tests.test_google_drive_document_source import XLSX, DriveFixture, item

    openpyxl = pytest.importorskip("openpyxl")

    def workbook(title, rows):
        xlsx = openpyxl.Workbook()
        xlsx.active.title = title
        for row in rows:
            xlsx.active.append(row)
        output = io.BytesIO()
        xlsx.save(output)
        return output.getvalue()

    invoices = workbook(
        "Faktury 2026",
        [
            ("Invoice ID", "Invoice Amount", "Currency", "Client ID", "Revision"),
            ("00047", 10.1, "CZK", "00007", 1),
            ("00047", 10.2, "CZK", "00007", 2),
            ("00048", 0.03, "CZK", "00007", 1),
        ],
    )
    csv_row = '00007,"Synthetic Client, Inc.",1'
    clients = (
        f"\ufeffClient ID,Name,Revision\r\n{csv_row}\r\n".encode()
        if raw_csv
        else workbook("Client list", [("Client ID", "Name", "Revision"), ("00007", "Synthetic Client", 1)])
    )

    class Workbooks(DriveFixture):
        def __init__(self):
            super().__init__()
            self.interrupt = False
            self.child = item("doc", "Invoices.xlsx", XLSX, parents=("source-root",))
            title, mime = ("Client list.csv", "text/csv") if raw_csv else ("Clients.xlsx", XLSX)
            self.refused = item("clients", title, mime, parents=("source-root",))

        def __call__(self, request):
            path = request.url.path
            if path.endswith("/changes") and request.url.params["pageToken"] == "last":
                return httpx.Response(200, json={"changes": [], "newStartPageToken": "last"})
            if path.endswith("/files/doc") and request.url.params.get("alt") == "media":
                return httpx.Response(503) if self.interrupt else httpx.Response(self.export_status, content=invoices)
            if path.endswith("/files/clients"):
                if request.url.params.get("alt") == "media":
                    return httpx.Response(200, content=clients)
                return httpx.Response(200, json=self.refused)
            return super().__call__(request)

    async def token(*args):
        return "synthetic-access"

    endpoint = Workbooks()
    monkeypatch.setattr(
        "src.net.ssrf_safe_client.build_client", lambda **_: httpx.Client(transport=httpx.MockTransport(endpoint))
    )
    monkeypatch.setattr(sync, "_google_token", token)
    monkeypatch.setattr(sync, "available_document_source_types", lambda: ["google_drive_documents"])
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    config = {"collection_id": CORPUS_ID, "client_id": "client", "root_id": "source-root"}
    repos.source_connections_repo().create(
        id="workbooks", name="Sheets", source_type="google_drive_documents", config=config
    )
    repos.users_repo().create("u", "u@example.com", "Reader")
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("workbooks", CORPUS_ID)
    assert access.set_reader("workbooks", "u", CORPUS_ID, "alice")
    repos.system_secrets_repo().upsert(
        sync.reader_secret_name("workbooks", "u"),
        json.dumps(
            {
                "subject": "alice",
                "binding": sync.connection_binding("google_drive_documents", config),
                "credential": {"client_secret": "synthetic", "refresh_token": "synthetic"},
            }
        ),
    )

    reader = {"id": "u", "email": "u@example.com"}
    amount = ExhaustiveQuery(
        "sum", "faktury_2026", "invoice_id", "invoice_amount", "CZK", version_field="revision", unit_field="currency"
    )
    relation = ExhaustiveQuery(
        "join",
        "faktury_2026",
        "invoice_id",
        "client_id",
        join_table="client_list",
        join_key="client_id",
        join_field="name",
        version_field="revision",
    )

    from src.db_pg import get_engine

    endpoint.interrupt = True
    with pytest.raises(sync.ManagedDocumentSyncError, match="could not be verified"):
        sync.run_document_reader_refresh("workbooks", "u")
    assert len(indexed) == 1 and access.visible_file_ids("workbooks", "u") == set()
    assert run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True).status == "incomplete"
    with get_engine().connect() as conn:
        persisted = conn.execute(
            sa.text("SELECT cursor FROM document_reader_access WHERE connection_id = 'workbooks' AND user_id = 'u'")
        ).scalar_one()
    checkpoint = sync._Checkpoint.model_validate_json(persisted)
    assert checkpoint.cursor is None and not checkpoint.documents
    assert [revision.file_id for revision in checkpoint.staged.values()] == indexed
    endpoint.interrupt = False
    assert sync.run_document_reader_refresh("workbooks", "u") == {"status": "ready", "indexed": 2}
    assert sync.run_document_reader_refresh("workbooks", "u") == {"status": "ready", "indexed": 2}
    assert len(indexed) == 2
    total = run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True)
    assert total.total == "10.23" and total.status == "complete"
    assert [x.values[0] for x in total.items] == ["00047", "00048"]
    citation = total.items[0].citations[0]
    assert citation.sheet == "Faktury 2026" and citation.cells == ("A3", "B3", "C3", "D3", "E3")
    assert citation.source_sha256 == hashlib.sha256(invoices).hexdigest()
    joined = run_exhaustive_for_collections(reader, [CORPUS_ID], relation, managed_only=True)
    name = "Synthetic Client, Inc." if raw_csv else "Synthetic Client"
    assert joined.status == "complete" and joined.items[0].values == ("00047", name)
    left, right = joined.items[0].citations
    assert left.sheet == "Faktury 2026"
    assert (
        right.sheet == (None if raw_csv else "Client list")
        and right.source_sha256 == hashlib.sha256(clients).hexdigest()
    )
    if raw_csv:
        assert (right.line, right.quote) == (2, csv_row)

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE document_reader_access SET evidence_verified_until = NULL WHERE user_id = 'u'"))
    assert access.visible_file_ids("workbooks", "u") == set(indexed)
    assert run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True).status == "incomplete"
    assert sync.run_document_reader_refresh("workbooks", "u") == {"status": "ready", "indexed": 2}
    assert run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True) == total

    access.revoke("workbooks", "u")
    withheld = run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True)
    assert withheld.status == "incomplete" and withheld.items == () and withheld.total is None

    endpoint.child.update(version="2", modifiedTime="2026-11-23T11:30:00Z")
    with pytest.raises(sync.ManagedDocumentSyncError, match="could not be verified"):
        sync.run_document_reader_refresh("workbooks", "u")
    assert run_exhaustive_for_collections(reader, [CORPUS_ID], amount, managed_only=True) == withheld


def test_managed_drive_approved_prose_uses_only_current_reader_records(repos, indexed, monkeypatch, tmp_path):
    import hashlib
    import json

    import httpx
    from cryptography.fernet import Fernet

    from app import instance_config
    from src.db_pg import get_engine
    from src.ingest import managed_document_sync as sync
    from src.ingest.exhaustive import ExhaustiveQuery
    from src.ingest.exhaustive_snapshot import run_exhaustive_for_collections
    from tests.test_google_drive_document_source import DriveFixture, item

    offers = "\ufeff# Promotions\r\nOffer Snow covers North.\r\nThe uplift is 12.50 pct.\r\n".encode()
    stores = "# Stores\nNorth belongs to Region A.\n".encode()
    directory = tmp_path / "document-evidence"
    directory.mkdir()
    approvals = {}
    get_value = instance_config.get_value

    def live_value(*path, **kwargs):
        if path == ("document_sources", "reviewed_manifests"):
            return approvals
        return get_value(*path, **kwargs)

    def approve(offer_records, *, stores_cover_offers=True):
        store_coverage = {"stores": [[[2, 0, 5], [2, 17, 25]]]}
        if stores_cover_offers:
            store_coverage["offers"] = []
        payload = json.dumps(
            {
                "version": 1,
                "connection_id": "prose",
                "collection_id": CORPUS_ID,
                "tables": {
                    "offers": {"columns": ["offer", "store", "uplift", "unit"], "numeric": ["uplift"]},
                    "stores": {"columns": ["store", "region"]},
                },
                "documents": {
                    hashlib.sha256(offers).hexdigest(): {"offers": offer_records, "stores": []},
                    hashlib.sha256(stores).hexdigest(): store_coverage,
                },
            }
        ).encode()
        digest = hashlib.sha256(payload).hexdigest()
        path = directory / f"{digest}.json"
        path.write_bytes(payload)
        approvals["prose"] = digest
        return path

    class Prose(DriveFixture):
        def __init__(self):
            super().__init__()
            self.child = item("doc", "Offers.md", "text/markdown", parents=("source-root",))
            self.refused = item("stores", "Stores.txt", "text/plain", parents=("source-root",))
            self.bob_earlier_child = None
            self.bob_child_visible = True

        def __call__(self, request):
            path = request.url.path
            if path.endswith("/changes") and request.url.params["pageToken"] == "last":
                return httpx.Response(200, json={"changes": [], "newStartPageToken": "last"})
            if path.endswith("/files") and self.reader == "bob" and request.url.params["q"].startswith("'source-root'"):
                if not self.bob_child_visible:
                    return httpx.Response(200, json={"files": []})
                if "pageToken" in request.url.params:
                    files = [self.child] if self.bob_earlier_child is not None else []
                    return httpx.Response(200, json={"files": files})
                if self.bob_earlier_child is not None:
                    return httpx.Response(200, json={"files": [self.bob_earlier_child], "nextPageToken": "files-2"})
            if path.endswith("/files/doc") and request.url.params.get("alt") == "media":
                return httpx.Response(200, content=offers)
            if path.endswith("/files/stores"):
                assert self.reader == "alice"
                if request.url.params.get("alt") == "media":
                    return httpx.Response(200, content=stores)
                return httpx.Response(200, json=self.refused)
            return super().__call__(request)

    async def token(*args):
        return "synthetic-access"

    endpoint = Prose()
    monkeypatch.setattr(instance_config, "get_value", live_value)
    monkeypatch.setattr(
        "src.net.ssrf_safe_client.build_client", lambda **_: httpx.Client(transport=httpx.MockTransport(endpoint))
    )
    monkeypatch.setattr(sync, "_google_token", token)
    monkeypatch.setattr(sync, "available_document_source_types", lambda: ["google_drive_documents"])
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    config = {"collection_id": CORPUS_ID, "client_id": "client", "root_id": "source-root"}
    repos.source_connections_repo().create(
        id="prose", name="Prose", source_type="google_drive_documents", config=config
    )
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("prose", CORPUS_ID)
    group = repos.user_groups_repo().create("Pilot Readers")
    repos.resource_grants_repo().create(group["id"], "collection", CORPUS_ID, assigned_by="u")
    for reader, subject in (("u", "alice"), ("other", "bob")):
        repos.users_repo().create(reader, f"{reader}@example.com", "Reader")
        repos.user_group_members_repo().add_member(reader, group["id"], source="admin")
        assert access.set_reader("prose", reader, CORPUS_ID, subject)
        repos.system_secrets_repo().upsert(
            sync.reader_secret_name("prose", reader),
            json.dumps(
                {
                    "subject": subject,
                    "binding": sync.connection_binding("google_drive_documents", config),
                    "credential": {"client_secret": "synthetic", "refresh_token": "synthetic"},
                }
            ),
        )

    total = ExhaustiveQuery("sum", "offers", "offer", "uplift", "pct", unit_field="unit")
    relation = ExhaustiveQuery(
        "join", "offers", "offer", "store", join_table="stores", join_key="store", join_field="region"
    )

    def exact(query, reader="u"):
        return run_exhaustive_for_collections(
            {"id": reader, "email": f"{reader}@example.com"}, [CORPUS_ID], query, managed_only=True
        )

    records = [[[2, 6, 10], [2, 18, 23], [3, 14, 19], [3, 20, 23]]]
    approve(records)
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert len(indexed) == 2
    result = exact(total)
    assert result.status == "complete" and result.total == "12.50"
    assert {citation.line for citation in result.items[0].citations} == {2, 3}
    assert {citation.source_sha256 for citation in result.items[0].citations} == {hashlib.sha256(offers).hexdigest()}
    assert exact(relation).items[0].values == ("Snow", "Region A")

    endpoint.reader = "bob"
    assert sync.run_document_reader_refresh("prose", "other") == {"status": "ready", "indexed": 1}
    assert exact(total, "other").total == "12.50"
    withheld = exact(relation, "other")
    assert withheld.status == "incomplete" and withheld.items == ()

    def bob_checkpoint():
        with get_engine().connect() as conn:
            return conn.execute(
                sa.text("SELECT cursor FROM document_reader_access WHERE connection_id = 'prose' AND user_id = 'other'")
            ).scalar_one()

    alice_files = access.visible_file_ids("prose", "u")
    bob_files = access.visible_file_ids("prose", "other")
    for different in ({"version": "0"}, {"parents": ["previous-folder"]}):
        published = bob_checkpoint()
        endpoint.bob_earlier_child = {**endpoint.child, **different}
        with pytest.raises(sync.ManagedDocumentSyncError, match="could not be verified"):
            sync.run_document_reader_refresh("prose", "other")
        assert not access.visible_file_ids("prose", "other")
        assert exact(total, "other").status == "incomplete"
        assert access.visible_file_ids("prose", "u") == alice_files
        assert bob_checkpoint() == published
        endpoint.bob_earlier_child = endpoint.child.copy()
        assert sync.run_document_reader_refresh("prose", "other") == {"status": "ready", "indexed": 1}
        assert access.visible_file_ids("prose", "other") == bob_files

    endpoint.bob_child_visible = False
    assert sync.run_document_reader_refresh("prose", "other") == {"status": "ready", "indexed": 0}
    assert not access.visible_file_ids("prose", "other")
    assert not sync._Checkpoint.model_validate_json(bob_checkpoint()).documents
    assert access.visible_file_ids("prose", "u") == alice_files

    endpoint.reader = "alice"
    approve(records, stores_cover_offers=False)
    assert exact(total).status == "incomplete"
    assert len(access.visible_file_ids("prose", "u")) == 2
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert exact(total).reason == "missing_evidence_coverage"
    assert exact(ExhaustiveQuery("list", "stores", "store", "region")).items[0].values == ("Region A",)
    assert len(indexed) == 3
    approvals.clear()
    assert exact(total).status == "incomplete"
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert len(access.visible_file_ids("prose", "u")) == 2
    assert exact(total).status == "incomplete"

    approved_path = approve(records)
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert exact(total).total == "12.50"
    approved_path.unlink()
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert len(access.visible_file_ids("prose", "u")) == 2
    assert exact(total).status == "incomplete"

    approve([[[9, 6, 10], *records[0][1:]]])
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert len(access.visible_file_ids("prose", "u")) == 2
    assert exact(total).status == "incomplete"

    approve(records)
    load_manifest = sync.load_review_manifest

    def load_then_replace(*args):
        manifest = load_manifest(*args)
        approve(records, stores_cover_offers=False)
        return manifest

    monkeypatch.setattr(sync, "load_review_manifest", load_then_replace)
    assert sync.run_document_reader_refresh("prose", "u") == {"status": "ready", "indexed": 2}
    assert len(access.visible_file_ids("prose", "u")) == 2
    assert exact(total).status == "incomplete"


def test_managed_collection_retirement_waits_for_projection_writers_and_drains_legacy_index(
    migrated_repos, migrated_indexed, monkeypatch, pg_engine
):
    repos, indexed, pg_engine_at_head = migrated_repos, migrated_indexed, pg_engine
    from alembic import command
    from fastapi import HTTPException

    from app.api import collections
    from app.worker.kinds import _run_collections_purge
    from tests.db_pg.test_alembic_roundtrip import _alembic_config

    repos.users_repo().create("u", "owner@example.org", "Owner")
    repos.source_connections_repo().create(
        id="managed", name="Managed", source_type="google_drive_documents", config={}
    )
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("managed", CORPUS_ID)
    assert access.bind("managed", "u", CORPUS_ID, "source-owner")
    wiki = Wiki()
    wiki.edit(_doc("p1", "A unique rollback fixture"))
    assert sync_documents(wiki, CORPUS_ID, sink=CollectionSink(managed_connection_id="managed")).failed == {}
    file_id = indexed[0]
    chunks = repos.corpus_chunks_repo()
    chunks.add_many([{"corpus_id": CORPUS_ID, "file_id": file_id, "ordinal": 0, "text": "rollback fixture"}])
    file = repos.corpus_files_repo().get(file_id)
    refresh = access.begin_refresh("managed", "u", "source-owner")
    assert access.publish(
        refresh, {file_id: file["sha256"]}, None, verified_at=datetime.now(UTC), lifetime=timedelta(minutes=5)
    )
    cfg = _alembic_config(str(pg_engine_at_head.url))
    with pytest.raises(RuntimeError, match="Retire managed document Collections"):
        command.downgrade(cfg, "0654_issue_comment_automated")
    assert access.visible_file_ids("managed", "u") == {file_id}

    def drain(collection_id, mode="all"):
        _run_collections_purge({"corpus_id": collection_id, "purge_content": mode})

    monkeypatch.setattr(collections, "_schedule_derived_purge", lambda *_: None)
    monkeypatch.setattr(collections, "_schedule_content_purge", drain)
    monkeypatch.setattr(collections, "_purge_derived_tabular_row_for_file", lambda *_: None)
    with access.collection_lock(CORPUS_ID, shared=True) as acquired:
        assert acquired
        with pytest.raises(RuntimeError, match="Wait for managed document refreshes"):
            command.downgrade(cfg, "0654_issue_comment_automated")
        with pytest.raises(HTTPException, match="document_source_refresh_in_progress"):
            collections.delete_collection(CORPUS_ID, {"id": "u"})
        assert access.visible_file_ids("managed", "u") == {file_id}

    collections.delete_collection(CORPUS_ID, {"id": "u"})
    assert access.visible_file_ids("managed", "u") == set()
    assert repos.file_corpora_repo().get(CORPUS_ID) is None
    assert repos.corpus_files_repo().get(file_id) is None
    assert chunks.list_for_corpus(CORPUS_ID) == []
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM corpus_file_sources")).scalar_one() == 0
    command.downgrade(cfg, "0654_issue_comment_automated")
    with pg_engine_at_head.connect() as conn:
        assert not sa.inspect(conn).has_table("document_source_collections")


def test_cached_library_facts_do_not_outlive_or_cross_a_managed_readers_access(repos, indexed):
    from app.web.library_state import cached_collection_facts_summary, reset_facts_summary_cache
    from src.sharepoint_access.scope import read_scope_for_request
    from src.source_access.principal import with_read_actor

    repos.users_repo().create("u", "owner@example.org", "Owner")
    repos.source_connections_repo().create(
        id="managed", name="Managed", source_type="google_drive_documents", config={}
    )
    access = repos.document_reader_access_repo()
    assert access.reserve_collection("managed", CORPUS_ID)
    assert access.bind("managed", "u", CORPUS_ID, "source-owner")
    file = CollectionSink(managed_connection_id="managed").ingest(CORPUS_ID, _doc("record", "Protected record"))
    revision = repos.corpus_files_repo().get(file.file_id)["sha256"]
    refresh = access.begin_refresh("managed", "u", "source-owner")
    assert access.publish(
        refresh, {file.file_id: revision}, None, verified_at=datetime.now(UTC), lifetime=timedelta(minutes=5)
    )
    graph = repos.graph_repo()
    fact_id = graph.create_node(type="engagement")
    graph.add_alias(fact_id=fact_id, type="engagement", natural_key="engagement:protected")
    graph.add_alias_source(type="engagement", natural_key="engagement:protected", corpus_id=CORPUS_ID)
    graph.add_claim(
        fact_id=fact_id,
        corpus_file_id=file.file_id,
        corpus_id=CORPUS_ID,
        file_sha256=revision,
        quote="Protected record",
        attrs={},
    )
    reader = {"id": "u", "email": "owner@example.org"}

    def facts_seen_by(user):
        scope = read_scope_for_request(user)
        return cached_collection_facts_summary(graph, user, scope, CORPUS_ID, limit=20, offset=0)["total"]

    reset_facts_summary_cache()
    assert facts_seen_by(reader) == 1
    assert facts_seen_by(with_read_actor(dict(reader), actor_user_id="admin", via="view_as")) == 0
    assert facts_seen_by(reader) == 1
    access.revoke("managed", "u")
    assert facts_seen_by(reader) == 0


def test_a_collection_reserved_during_a_read_stays_hidden_from_it(repos, indexed, pg_engine_at_head):
    from src.sharepoint_access.scope import read_scope_for_request

    repos.users_repo().create("u", "owner@example.org", "Owner")
    repos.source_connections_repo().create(
        id="managed", name="Managed", source_type="google_drive_documents", config={}
    )
    scope = read_scope_for_request({"id": "u", "email": "owner@example.org"}).widened_by_file_grant(CORPUS_ID)
    with scope.pinned_managed_reads():
        assert repos.document_reader_access_repo().reserve_collection("managed", CORPUS_ID)
        CollectionSink(managed_connection_id="managed").ingest(CORPUS_ID, _doc("record", "Protected record"))
        files = scope.readable_files("rf")
        with pg_engine_at_head.connect() as conn:
            assert conn.execute(sa.text(f"SELECT rf.id FROM {files.text}"), files.params).all() == []


def test_admin_repoint_after_retirement_and_empty_reservation_reuse(repos, indexed, monkeypatch):
    from cryptography.fernet import Fernet
    from fastapi import BackgroundTasks, HTTPException, Response

    from app.api import admin_source_connections as admin
    from app.api import collections
    from app.worker.kinds import _run_collections_purge
    from src.ingest.managed_document_sync import reader_secret_name

    sources = repos.source_connections_repo()
    access = repos.document_reader_access_repo()
    corpora = repos.file_corpora_repo()
    original = {"collection_id": CORPUS_ID, "client_id": "sample-client", "root_id": "first"}
    target = corpora.create(name="Replacement", slug="replacement", description=None, created_by="u")
    config = {**original, "collection_id": target}
    sources.create(id="managed-source", name="Documents", source_type="google_drive_documents", config=original)
    assert access.reserve_collection("managed-source", CORPUS_ID)
    wiki = Wiki()
    wiki.edit(_doc("p1", "Original source evidence"))
    assert sync_documents(wiki, CORPUS_ID, sink=CollectionSink(managed_connection_id="managed-source")).failed == {}
    file_id = indexed[0]
    repos.corpus_chunks_repo().add_many(
        [{"corpus_id": CORPUS_ID, "file_id": file_id, "ordinal": 0, "text": "Original source evidence"}]
    )
    monkeypatch.setattr(admin, "available_document_source_types", lambda: {"google_drive_documents"})
    monkeypatch.setattr(collections, "_schedule_derived_purge", lambda *_: None)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    vault = repos.system_secrets_repo()
    secret = reader_secret_name("managed-source", "u")
    vault.upsert(secret, "synthetic credential")
    corpora.soft_delete(CORPUS_ID)
    update = admin.UpdateConnectionBody(config=config)
    with access.connection_lock("managed-source", shared=True) as enrollment:
        assert enrollment
        with pytest.raises(HTTPException, match="document_source_connection_busy"):
            admin.update_connection("managed-source", update, BackgroundTasks(), {"id": "u"})
    with pytest.raises(HTTPException, match="document_source_collection_already_bound"):
        admin.update_connection("managed-source", update, BackgroundTasks(), {"id": "u"})
    assert access.reservation_for(CORPUS_ID) == "managed-source"
    assert vault.has(secret)

    _run_collections_purge({"corpus_id": CORPUS_ID, "purge_content": "all"})
    changed = admin.update_connection("managed-source", update, BackgroundTasks(), {"id": "u"})
    assert changed["config"] == config
    assert access.reservation_for(CORPUS_ID) is None
    assert not vault.has(secret)
    assert access.reserve_collection("managed-source", target)
    admin.delete_connection("managed-source", Response(), BackgroundTasks(), _user={"id": "u"})
    assert access.reservation_for(target) is None

    sources.create(id="abandoned", name="Abandoned", source_type="google_drive_documents", config=config)
    assert access.reserve_collection("abandoned", target)
    sources.delete("abandoned")
    sources.create(id="replacement", name="Replacement", source_type="google_drive_documents", config=config)
    assert access.reserve_collection("replacement", target)
    assert access.reservation_for(target) == "replacement"

    assert sync_documents(wiki, target, sink=CollectionSink(managed_connection_id="replacement")).failed == {}
    admin.delete_connection("replacement", Response(), BackgroundTasks(), _user={"id": "u"})
    assert access.reservation_for(target) == "replacement"
    sources.create(id="next-source", name="Next source", source_type="google_drive_documents", config=config)
    assert not access.reserve_collection("next-source", target)
    assert repos.corpus_files_repo().get(indexed[-1])["corpus_id"] == target


def test_confluence_initial_bind_refuses_another_owners_private_collection(seeded_app_both):
    from src.repositories import file_corpora_repo

    collections = file_corpora_repo()
    foreign = collections.create(
        name="Analyst Library", slug="analyst-library", description=None, created_by="analyst1"
    )
    owned = collections.create(name="Admin Library", slug="admin-library", description=None, created_by="admin1")
    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    config = {
        "site_url": "https://example.atlassian.net",
        "cloud_id": "48c9bb16-f9a4-42ca-9640-98894a4f091b",
        "space_id": "17",
        "service_account_email": "source@example.org",
    }
    url = "/api/admin/source-connections"
    binding = {"name": "Confluence Pilot", "source_type": "confluence_service"}
    refused = client.post(url, json={**binding, "config": {**config, "collection_id": foreign}}, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "confluence_service_requires_private_collection"
    allowed = client.post(url, json={**binding, "config": {**config, "collection_id": owned}}, headers=headers)
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["config"]["collection_id"] == owned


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
