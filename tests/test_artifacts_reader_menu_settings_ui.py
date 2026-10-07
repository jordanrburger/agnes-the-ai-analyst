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

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)
    monkeypatch.setattr(artifacts, "_service", lambda: fake_service)
    monkeypatch.setattr(artifacts, "_require_read", _fake_require_level(fake_repo, "read"))

    app.dependency_overrides[artifacts._service] = lambda: fake_service
    app.dependency_overrides[artifacts._require_read] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[artifacts._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[artifacts._require_owner] = _fake_require_level(fake_repo, "owner")

    yield seeded_app["client"]

    app.dependency_overrides.pop(artifacts._service, None)
    app.dependency_overrides.pop(artifacts._require_read, None)
    app.dependency_overrides.pop(artifacts._require_manage, None)
    app.dependency_overrides.pop(artifacts._require_owner, None)


@pytest.fixture
def owner_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def _readers_panel(html: str) -> str:
    return html.split('id="pd-readers"', 1)[1].split("</section>", 1)[0]


# ---------------------------------------------------------------------------
# The mapping's own completeness (no HTTP — fails the instant a vocabulary
# key is added to READER_MENU_ITEMS without a label here).
# ---------------------------------------------------------------------------
def test_reader_menu_item_meta_covers_every_item():
    from app.web.router import _READER_MENU_ITEM_META

    assert set(_READER_MENU_ITEM_META) == set(READER_MENU_ITEMS)
    for key, (group, label) in _READER_MENU_ITEM_META.items():
        assert group in ("primary", "read", "ai", "footer")
        assert label.strip()


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def test_master_checkbox_is_relabeled_show_document_menu(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Menu doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert 'id="pd-reader-menu"' in readers
    assert "Show document menu" in readers
    assert "Reader menu" not in readers
    assert "A small menu on the document: copy link, comment, versions, present and more." in readers


def test_intro_note_mentions_choosing_shortcuts(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Intro doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "which of its shortcuts you choose to show" in readers


def test_fieldset_lists_one_checkbox_per_reader_menu_item(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "All items doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "Menu shortcuts" in readers
    assert 'id="pd-menu-items"' in readers
    for key in READER_MENU_ITEMS:
        assert f'id="pd-menu-item-{key}"' in readers
        assert f'data-menu-item="{key}"' in readers


def test_labels_match_the_reader_menu_grouping(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Labels doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    for expected in (
        "Copy link",
        "Comment",
        "Present as slides",
        "Version history",
        "Download Markdown",
        "Copy for an AI assistant",
        "About artifacts",
    ):
        assert expected in readers
    # Brand-aware, default brand "Agnes" — see `_reader_menu_item_label`.
    assert "Ask Agnes / Agnes chat" in readers


def test_all_items_checked_when_hidden_list_is_absent(web_client, owner_headers, fake_service):
    """`pub.reader_menu_hidden` may not exist yet (builder A's column) —
    missing/None must read as "nothing hidden", i.e. every box checked."""
    pub = _make_pub(fake_service, "No column yet doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    for key in READER_MENU_ITEMS:
        block = readers.split(f'data-menu-item="{key}"', 1)[0].rsplit("<input", 1)[1]
        assert "checked" in block


def test_hidden_items_render_unchecked_others_checked(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Partial hidden doc")
    fake_service.repo.update_settings(pub["id"], reader_menu_hidden=["comment", "present"])
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    hidden_block = readers.split('data-menu-item="comment"', 1)[0].rsplit("<input", 1)[1]
    assert "checked" not in hidden_block
    shown_block = readers.split('data-menu-item="copy_link"', 1)[0].rsplit("<input", 1)[1]
    assert "checked" in shown_block


def test_not_access_control_note_and_show_all_button(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Note doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "Hiding a shortcut does not restrict access through its URL." in readers
    assert 'id="pd-menu-items-show-all"' in readers
    assert "Show all" in readers


def test_present_hint_when_presentation_is_off(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Off deck")
    fake_service.repo.update_settings(pub["id"], presentation="off")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    present_block = readers.split('data-menu-item="present"', 1)[1].split("</div>", 1)[0]
    assert "Unavailable: presentation is off" in present_block


def test_present_hint_absent_when_presentation_is_on(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Available deck")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    present_block = readers.split('data-menu-item="present"', 1)[1].split("</div>", 1)[0]
    assert "Unavailable: presentation is off" not in present_block


def test_comment_and_chat_hints(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Hints doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    comment_block = readers.split('data-menu-item="comment"', 1)[1].split("</div>", 1)[0]
    assert "Shown to readers who may comment" in comment_block
    chat_block = readers.split('data-menu-item="chat"', 1)[1].split("</div>", 1)[0]
    assert "Ask Agnes when it is on for this document, otherwise Open in Agnes chat" in chat_block


def test_fieldset_disabled_when_document_menu_off(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Menu off doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=False,
        password=None,
        design_system_ref=None,
    )
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    fieldset_tag = readers.split("<fieldset", 1)[1].split(">", 1)[0]
    assert "disabled" in fieldset_tag


def test_fieldset_enabled_when_document_menu_on(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Menu on doc")
    readers = _readers_panel(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    fieldset_tag = readers.split("<fieldset", 1)[1].split(">", 1)[0]
    assert "disabled" not in fieldset_tag


def test_status_line_notes_hidden_shortcut_count(web_client, owner_headers, fake_service):
    pub = _make_pub(fake_service, "Status doc")
    fake_service.repo.update_settings(pub["id"], reader_menu_hidden=["comment"])
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    status = text.split('id="pd-readers"', 1)[1].split("data-section-status", 1)[1]
    assert "1 shortcut hidden" in status


def test_status_line_notes_menu_off(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Menu off status doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=False,
        password=None,
        design_system_ref=None,
    )
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    status = text.split('id="pd-readers"', 1)[1].split("data-section-status", 1)[1]
    assert "menu off" in status


def test_viewer_never_sees_the_menu_shortcuts_fieldset(web_client, fake_service, seeded_app):
    """Manage-only, same gate as the rest of For readers."""
    pub = _make_pub(fake_service, "Reader-only doc")
    viewer_headers = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert 'id="pd-menu-items"' not in text


# ---------------------------------------------------------------------------
# artifacts.js: the save handler always sends reader_menu_hidden
# ---------------------------------------------------------------------------
def test_save_readers_js_sends_reader_menu_hidden():
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    handler_start = js.index('$("pd-save-readers")')
    handler = js[handler_start : js.index("Ask Agnes (spec")]
    assert "reader_menu_hidden" in handler
    assert "data-menu-item" in handler


def test_save_readers_js_toggles_fieldset_disabled_on_master_change():
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    section = js[js.index('const menuItemsFieldset = $("pd-menu-items")') : js.index('$("pd-save-readers")')]
    assert "menuItemsFieldset.disabled" in section
    assert 'addEventListener("change"' in section


def test_save_readers_js_show_all_button_checks_every_item():
    from pathlib import Path

    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    section = js[js.index('const showAllBtn = $("pd-menu-items-show-all")') : js.index('$("pd-save-readers")')]
    assert "box.checked = true" in section
