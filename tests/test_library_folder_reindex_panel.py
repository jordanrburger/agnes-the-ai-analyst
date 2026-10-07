from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api import collection_folder_reindex as route_module
from connectors.sharepoint.folder_reindex import FeedingScope
from tests.test_api_collections import _auth, _seed_files_direct


@pytest.fixture
def feed(monkeypatch):
    state: dict = {"feeds": [FeedingScope({"id": "conn1"}, {"source_scope_id": "b!drive1"})], "as_of": None}
    monkeypatch.setattr(route_module, "_require_postgres_app_state", lambda: None)
    monkeypatch.setattr("app.api.admin_sharepoint._extraction_readiness", lambda: (True, None))
    monkeypatch.setattr(route_module, "plain_feeding_scopes", lambda _collection_id: state["feeds"])
    monkeypatch.setattr(route_module, "folder_up_to_date_as_of", lambda _collection_id, _folder: state["as_of"])
    return state


@pytest.fixture
def collection(seeded_app):
    body = (
        seeded_app["client"]
        .post("/api/collections", json={"name": "Folder Panel"}, headers=_auth(seeded_app["admin_token"]))
        .json()
    )
    _seed_files_direct(body["id"], ["a.pdf", "b.pdf"], path_prefix="Reports/Q1")
    return body


def _page(seeded_app, slug, query=""):
    return seeded_app["client"].get(f"/library/{slug}{query}", headers=_auth(seeded_app["admin_token"])).text


def test_a_folder_the_collection_shows_gets_the_button_and_never_synced(seeded_app, collection, feed):
    html = _page(seeded_app, collection["slug"], "?q=Reports/Q1")
    assert "Reindex folder “Reports/Q1”" in html
    assert 'data-path="Reports/Q1"' in html
    assert "Never synced" in html
    assert 'id="folder-reindex-confirm"' not in html


def test_a_big_folder_keeps_its_size_warning_hidden_until_the_click(seeded_app, collection, feed, monkeypatch):
    monkeypatch.setattr(route_module, "FOLDER_SIZE_NOTICE_FILES", 1)
    html = _page(seeded_app, collection["slug"], "?q=Reports/Q1")
    assert 'role="alertdialog" aria-labelledby="folder-reindex-size" hidden>' in html
    assert "This folder has about 2 files. Reindexing it may take several minutes." in html
    assert 'id="folder-reindex-confirm-btn"' in html


def test_the_size_counts_only_files_under_the_folder_not_every_search_match(seeded_app, collection, feed, monkeypatch):
    _seed_files_direct(collection["id"], ["c.pdf", "d.pdf"], path_prefix="Archive/Reports/Q1-old")
    monkeypatch.setattr(route_module, "FOLDER_SIZE_NOTICE_FILES", 2)
    html = _page(seeded_app, collection["slug"], "?q=Reports/Q1")
    assert "Reindex folder “Reports/Q1”" in html
    assert 'id="folder-reindex-confirm"' not in html


def test_the_date_is_the_start_of_the_covering_run(seeded_app, collection, feed):
    feed["as_of"] = datetime(2026, 10, 7, 9, 34, tzinfo=UTC)
    html = _page(seeded_app, collection["slug"], "?q=Reports")
    assert 'Files up to date as of <time datetime="2026-10-07T09:34:00+00:00"' in html


@pytest.mark.parametrize("query", ["", "?q=Reports/Q", "?q=a.pdf", "?q=Elsewhere"])
def test_no_button_without_a_folder_the_collection_shows(seeded_app, collection, feed, query):
    assert 'id="folder-reindex-btn"' not in _page(seeded_app, collection["slug"], query)


def test_no_button_for_a_collection_no_plain_sharepoint_scope_feeds(seeded_app, collection, feed):
    feed["feeds"] = []
    assert 'id="folder-reindex-btn"' not in _page(seeded_app, collection["slug"], "?q=Reports/Q1")


def test_no_button_on_the_duckdb_app_state_backend(seeded_app, collection, feed, monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def _duckdb() -> None:
        raise RequiresPostgresBackend("corpus_file_sources")

    monkeypatch.setattr(route_module, "_require_postgres_app_state", _duckdb)
    assert 'id="folder-reindex-btn"' not in _page(seeded_app, collection["slug"], "?q=Reports/Q1")


@pytest.mark.parametrize(
    ("files", "level"), [(5_000, None), (5_001, "notice"), (50_000, "notice"), (50_001, "warning")]
)
def test_the_size_level_follows_the_folder_file_count(files, level):
    assert route_module.folder_size_level(files) == level


LINK = "https://agnes.sharepoint.com/:f:/s/team/EabcDEF"


def _link_resolves_to(monkeypatch, result):
    from connectors.sharepoint.folder_reindex import ResolvedFolder

    async def _resolve_link(collection_id, link, *, can_access):
        if result is None:
            from connectors.sharepoint.folder_reindex import FolderRefusal, RefusalReason

            return FolderRefusal(RefusalReason.NOT_FOUND)
        return ResolvedFolder("conn1", "b!drive1", "b!drive1", "01NEW", collection_id, result, (collection_id,))

    monkeypatch.setattr(route_module, "resolve_link", _resolve_link)


def test_a_pasted_link_filters_to_its_folder_and_offers_the_button_even_before_it_is_shown(
    seeded_app, collection, feed, monkeypatch
):
    _link_resolves_to(monkeypatch, "Projects/Brand New")
    html = _page(seeded_app, collection["slug"], f"?q={LINK}")
    assert "Reindex folder “Projects/Brand New”" in html
    assert f'data-link="{LINK}"' in html
    assert 'value="Projects/Brand New"' in html


def test_a_link_that_is_not_a_folder_of_the_collection_says_so_and_offers_nothing(
    seeded_app, collection, feed, monkeypatch
):
    _link_resolves_to(monkeypatch, None)
    html = _page(seeded_app, collection["slug"], f"?q={LINK}")
    assert "This SharePoint link is not a folder of this collection that you can reindex." in html
    assert 'id="folder-reindex-btn"' not in html


def test_a_link_to_another_host_is_refused_without_any_graph_call(seeded_app, collection, feed, monkeypatch):
    async def _never(*args, **kwargs):
        raise AssertionError("no Graph lookup for a non-SharePoint host")

    monkeypatch.setattr(route_module, "resolve_link", _never)
    html = _page(seeded_app, collection["slug"], "?q=https://intranet.example.com/projects")
    assert "This SharePoint link is not a folder of this collection that you can reindex." in html
