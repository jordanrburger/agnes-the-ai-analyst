from __future__ import annotations

import pytest

from tests.db_pg import test_brain_pages_sync_pg as sync_tests
from tests.db_pg.test_brain_pages_comments_pg import pages  # noqa: F401

pytestmark = pytest.mark.pg

world = sync_tests.world


def _own(user: str) -> str:
    from src.artifacts.service import service

    return service().create(
        actor={"id": user},
        title="Revenue notes",
        content={"markdown": "# Revenue notes\n\nRevenue is booked monthly.\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )["id"]


def _ids(w, user: str, **params) -> set[str]:
    response = w.client.get("/api/artifacts", params={"limit": 200, **params}, headers=w.headers(user))
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()["data"]}


def test_plain_list_and_search_exclude_brain_pages(pages):  # noqa: F811
    own = _own("reader1")
    plain = _ids(pages, "reader1")
    assert own in plain and pages.everyone not in plain
    searched = _ids(pages, "reader1", q="revenue")
    assert own in searched and pages.everyone not in searched
    reviewed = pages.client.get("/api/artifacts/review", params={"limit": 200}, headers=pages.headers("reader1"))
    if reviewed.status_code == 200:
        assert pages.everyone not in {row["id"] for row in reviewed.json()["data"]}


def test_origin_brain_lists_them_with_switch_on(pages):  # noqa: F811
    own = _own("reader1")
    listed = _ids(pages, "reader1", origin="brain")
    assert pages.everyone in listed
    assert own not in listed


def test_origin_brain_hides_pages_the_caller_cannot_read(pages):  # noqa: F811
    finance = str(sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"])
    assert finance not in _ids(pages, "reader1", origin="brain")


def test_origin_brain_empty_with_switch_off(pages, monkeypatch):  # noqa: F811
    sync_tests._switches(monkeypatch, brain_pages=False)
    assert _ids(pages, "reader1", origin="brain") == set()
    assert pages.everyone not in _ids(pages, "reader1")


def test_origin_brain_needs_no_confluence_import(pages, monkeypatch):  # noqa: F811
    from app.api import artifacts as api
    from src.artifacts.errors import ArtifactError

    def refuse():
        raise ArtifactError("page_tree_disabled", "off", status=404)

    monkeypatch.setattr(api.page_tree, "require_enabled", refuse)
    assert pages.everyone in _ids(pages, "reader1", origin="brain")


def test_brain_page_gets_no_preview_job(pages, monkeypatch):  # noqa: F811
    from app.render import previews as worker
    from src.artifacts import previews

    queued: list[str] = []

    class Recorder:
        def enqueue(self, artifact_id, number, reason):
            queued.append(artifact_id)
            return False

    monkeypatch.setattr("app.render.settings.previews_enabled", lambda: True)
    monkeypatch.setattr(previews, "available", lambda: True)
    monkeypatch.setattr(previews, "_repo", lambda: Recorder())
    monkeypatch.setattr(worker, "kick", lambda: None)
    own = _own("reader1")
    queued.clear()
    previews.enqueue_after_publish(pages.everyone)
    assert queued == []
    previews.enqueue_after_publish(own)
    assert queued == [own]


def _mcp_list(w, user: str, monkeypatch, **kwargs) -> dict:
    import asyncio
    from urllib.parse import urlsplit

    import httpx

    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp import foundation_tools

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None, timeout=None):
            answer = w.client.get(urlsplit(url).path, params=params, headers=w.headers(user))
            return httpx.Response(answer.status_code, json=answer.json(), request=httpx.Request("GET", url))

    monkeypatch.setattr(foundation_tools, "_self_call_client", lambda: _Client())
    reset = mcp_http._current_token.set("test-token")
    try:
        return asyncio.run(mcp_http.artifact_list(**kwargs))
    finally:
        mcp_http._current_token.reset(reset)


def test_search_adds_readable_brain_pages_labelled(pages, monkeypatch):  # noqa: F811
    finance = str(sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"])
    found = _mcp_list(pages, "fin1", monkeypatch, q="payroll")
    assert finance not in {row["id"] for row in found["data"]}
    labelled = {row["id"]: row["origin"] for row in found["brain_pages"]}
    assert labelled.get(finance) == "brain"
    other = _mcp_list(pages, "reader1", monkeypatch, q="payroll")
    assert finance not in {row["id"] for row in other.get("brain_pages", [])}
    assert "brain_pages" not in _mcp_list(pages, "fin1", monkeypatch, q="payroll", view="mine")


def test_brain_pages_report_the_brain_audience(pages):  # noqa: F811
    from src.brain_pages.access import brain_sharing
    from src.brain_pages.publish import NOBODY, Publisher

    finance = str(sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"])
    response = pages.client.get(
        "/api/artifacts", params={"origin": "brain", "limit": 200}, headers=pages.headers("fin1")
    )
    assert response.status_code == 200, response.text
    labels = {row["id"]: row["access_label"] for row in response.json()["data"]}
    assert labels[pages.everyone] == "everyone" and labels[finance] == "selected"

    def sharing(artifact_id: str) -> dict:
        found = pages.client.get(
            f"/api/artifacts/{artifact_id}", params={"include": "viewer"}, headers=pages.headers("fin1")
        )
        assert found.status_code == 200, found.text
        return found.json()["viewer"]["sharing"]

    assert sharing(pages.everyone)["level"] == "everyone"
    assert sharing(finance)["level"] == "groups" and sharing(finance)["groups"] == ["Finance"]
    assert Publisher(sync_tests._brain_actor()).share(finance, NOBODY)
    assert brain_sharing(finance) == {"level": "private"}


def test_recently_opened_keeps_readable_brain_pages(pages, monkeypatch):  # noqa: F811
    from datetime import UTC, datetime

    from src.repositories import artifact_recent_opens_repo

    sync_tests._switches(monkeypatch, artifact_recently_opened=True)
    finance = str(sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"])
    own = _own("reader1")
    for artifact_id in (pages.everyone, finance, own):
        assert artifact_recent_opens_repo().record(
            user_id="reader1", artifact_id=artifact_id, title="Seen", share_id=None, opened_at=datetime.now(UTC)
        )
    response = pages.client.get("/api/me/recent-artifacts", headers=pages.headers("reader1"))
    assert response.status_code == 200, response.text
    available = {row["artifact_id"]: row["accessible"] for row in response.json()["items"]}
    assert available[pages.everyone] is True and available[own] is True
    assert available.get(finance) is not True
    visible = artifact_recent_opens_repo().page_visible(
        "reader1",
        days=30,
        limit=10,
        group_ids=[],
        include_everyone=True,
        principal_ids=[],
        principal_agent_id=None,
        brain_ids=[pages.everyone],
    )
    assert pages.everyone in {row["artifact_id"] for row in visible}
    assert finance not in {row["artifact_id"] for row in visible}
