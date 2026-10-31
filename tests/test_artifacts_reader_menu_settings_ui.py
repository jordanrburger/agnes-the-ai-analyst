"""For readers → "Menu shortcuts" fieldset on the artifact detail page: the
author-facing settings UI for the reader menu's per-item deny-list
(`reader_menu_hidden`, `src/artifacts/reader_menu.py`). Same fixture idiom
as `tests/test_artifacts_web.py` (see that module's docstring for why).

The API column/PATCH field this UI reads and writes is builder A's in the
same wave, so `pub.reader_menu_hidden` may not exist on the fake repo's rows
at all — every fixture below relies on `_reader_menu_items_context` treating
a missing/None value as "nothing hidden" (see `app/web/router.py`).
"""

from __future__ import annotations

import pytest

from app.api import artifacts
from src.artifacts.reader_menu import READER_MENU_ITEMS
from tests.test_artifacts_api import _fake_require_level
from tests.test_artifacts_web import FakeDecisionsRepo, FakeDesignSystemsRepo, _make_pub


@pytest.fixture
def fake_repo():
    from tests.test_artifacts_api import FakeArtifactsRepo

    return FakeArtifactsRepo()


@pytest.fixture
def fake_comments_repo():
    from tests.test_artifacts_api import FakeCommentsRepo

    return FakeCommentsRepo()


@pytest.fixture
def fake_config() -> dict:
    return {
        "enabled": True,
        "host": "hub.agnes.example.com",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }


@pytest.fixture
def fake_service(fake_repo, fake_comments_repo, fake_config):
    from app.instance_config import artifacts_limits
    from src.artifacts.decisions import Decisions
    from src.artifacts.service import ArtifactsService

    service = ArtifactsService(
        repo=fake_repo,
        comments_repo=fake_comments_repo,
        store=__import__("tests.artifacts.fakes", fromlist=["FakeObjectStore"]).FakeObjectStore(),
        limits=artifacts_limits(),
        config=fake_config,
        design_systems_repo=FakeDesignSystemsRepo(),
    )
    service._decisions = Decisions(service, FakeDecisionsRepo())
    return service


@pytest.fixture
def web_client(seeded_app, fake_service, fake_repo, fake_config, monkeypatch):
    app = seeded_app["client"].app
    service_dep, require_read_dep = artifacts._service, artifacts._require_read

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    monkeypatch.setattr(artifacts, "_service", lambda: fake_service)
    monkeypatch.setattr(artifacts, "_require_read", _fake_require_level(fake_repo, "read"))

    app.dependency_overrides[service_dep] = lambda: fake_service
    app.dependency_overrides[require_read_dep] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[artifacts._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[artifacts._require_owner] = _fake_require_level(fake_repo, "owner")

    yield seeded_app["client"]

    app.dependency_overrides.pop(service_dep, None)
    app.dependency_overrides.pop(require_read_dep, None)
    app.dependency_overrides.pop(artifacts._require_manage, None)
    app.dependency_overrides.pop(artifacts._require_owner, None)


@pytest.fixture
def owner_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def _page_context(web_client, pub: dict, headers: dict) -> dict:
    r = web_client.get(f"/api/artifacts/{pub['id']}/page-context", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _items(web_client, pub: dict, headers: dict) -> dict[str, dict]:
    return {item["key"]: item for item in _page_context(web_client, pub, headers)["reader_menu_items"]}


# ---------------------------------------------------------------------------
# The mapping's own completeness (no HTTP — fails the instant a vocabulary
# key is added to READER_MENU_ITEMS without a label here).
# ---------------------------------------------------------------------------
def test_reader_menu_item_meta_covers_every_item():
    from app.web.artifact_page_state import READER_MENU_ITEM_META

    assert set(READER_MENU_ITEM_META) == set(READER_MENU_ITEMS)
    for key, (group, label) in READER_MENU_ITEM_META.items():
        assert group in ("primary", "read", "ai", "footer")
        assert label.strip()


def test_labels_match_the_reader_menu_grouping(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Labels doc")
    labels = {item["label"] for item in _items(web_client, pub, owner_headers).values()}
    for expected in (
        "Copy link",
        "Comment",
        "Present as slides",
        "Version history",
        "Download Markdown",
        "Copy for an AI assistant",
        "About artifacts",
    ):
        assert expected in labels
    # Brand-aware, default brand "Agnes" — see `_reader_menu_item_label`.
    assert "Ask Agnes / Agnes chat" in labels


def test_hidden_items_render_unchecked_others_checked(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Partial hidden doc")
    fake_service.repo.update_settings(pub["id"], reader_menu_hidden=["comment", "present"])
    items = _items(web_client, pub, owner_headers)
    assert items["comment"]["checked"] is False
    assert items["copy_link"]["checked"] is True


def test_present_hint_when_presentation_is_off(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Off deck")
    fake_service.repo.update_settings(pub["id"], presentation="off")
    assert _items(web_client, pub, owner_headers)["present"]["hint"] == "Unavailable: presentation is off"


def test_present_hint_absent_when_presentation_is_on(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Available deck")
    assert _items(web_client, pub, owner_headers)["present"]["hint"] != "Unavailable: presentation is off"


def test_comment_and_chat_hints(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Hints doc")
    items = _items(web_client, pub, owner_headers)
    assert "Shown to readers who may comment" in items["comment"]["hint"]
    assert "Ask Agnes when it is on for this document, otherwise Open in Agnes chat" in items["chat"]["hint"]


def test_viewer_never_sees_the_menu_shortcuts_fieldset(web_client, fake_service, seeded_app):
    """Manage-only, same gate as the rest of For readers."""
    pub = _make_pub(fake_service, "Reader-only doc")
    viewer_headers = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
    assert not _page_context(web_client, pub, viewer_headers).get("reader_menu_items")
