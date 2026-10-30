from __future__ import annotations

import pytest

from app.api import collection_folder_reindex as route_module
from connectors.sharepoint.folder_reindex import FeedingScope
from tests.helpers.read_scope import collection_scope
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


def _page(seeded_app, slug, q):
    resp = seeded_app["client"].get(
        f"/api/library/collections/{slug}", params={"q": q}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_the_size_counts_only_files_under_the_folder_not_every_search_match(seeded_app, collection, feed, monkeypatch):
    _seed_files_direct(collection["id"], ["c.pdf", "d.pdf"], path_prefix="Archive/Reports/Q1-old")
    monkeypatch.setattr(route_module, "FOLDER_SIZE_NOTICE_FILES", 2)
    panel = _page(seeded_app, collection["slug"], "Reports/Q1")["folder_reindex"]
    assert panel["path"] == "Reports/Q1"
    assert panel["files_in_folder"] == 2
    assert panel["size_level"] is None


def test_a_reload_during_a_reindex_hands_the_page_the_running_job(seeded_app, collection, feed):
    from connectors.sharepoint.folder_reindex import FOLDER_REINDEX_JOB_KIND
    from src.repositories import jobs_repo

    assert (
        route_module.folder_reindex_panel(collection["id"], "Reports/Q1", None, collection_scope(None)).active_job_id
        is None
    )
    job = jobs_repo().enqueue(FOLDER_REINDEX_JOB_KIND, {"collection_id": collection["id"], "rel_path": "Reports/Q1"})

    assert (
        route_module.folder_reindex_panel(collection["id"], "Reports/Q1", None, collection_scope(None)).active_job_id
        == job["id"]
    )


def test_no_button_on_the_duckdb_app_state_backend(seeded_app, collection, feed, monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def _duckdb() -> None:
        raise RequiresPostgresBackend("corpus_file_sources")

    monkeypatch.setattr(route_module, "_require_postgres_app_state", _duckdb)
    assert _page(seeded_app, collection["slug"], "Reports/Q1")["folder_reindex"] is None


def test_a_link_to_another_host_is_refused_without_any_graph_call(seeded_app, collection, feed, monkeypatch):
    async def _never(*args, **kwargs):
        raise AssertionError("no Graph lookup for a non-SharePoint host")

    monkeypatch.setattr(route_module, "resolve_link", _never)
    page = _page(seeded_app, collection["slug"], "https://intranet.example.com/projects")
    assert page["folder_link_refused"] is True
    assert page["folder_reindex"] is None
