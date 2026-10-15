"""Artifact detail page: Rename for editors and the caller's own tags.

Same faked-service fixtures as `tests/test_artifacts_web.py`; the PG-only tags
repo is replaced by an in-memory stand-in.
"""

from __future__ import annotations

import pytest

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


class _Tags:
    def __init__(self, tags):
        self._tags = tags

    def tags_on(self, user_id, artifact_id):
        return list(self._tags)


@pytest.fixture
def with_tags(monkeypatch):
    def install(tags):
        monkeypatch.setattr("src.repositories.artifact_user_tags_repo", lambda: _Tags(tags))

    return install


def _page(web_client, headers, pub_id):  # noqa: F811
    return web_client.get(f"/artifacts/{pub_id}", headers=headers).text


def test_an_editor_can_rename_from_the_header_menu(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Board pack")
    text = _page(web_client, owner_headers, pub["id"])
    assert 'id="pd-rename"' in text
    assert 'data-pub-title="Board pack"' in text


def test_a_plain_reader_gets_no_rename(web_client, viewer_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Board pack")
    assert 'id="pd-rename"' not in _page(web_client, viewer_headers, pub["id"])


def test_a_trashed_artifact_cannot_be_renamed(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Board pack")
    fake_service.trash(actor={"id": "analyst1"}, artifact_id=pub["id"])
    assert 'id="pd-rename"' not in _page(web_client, owner_headers, pub["id"])


def test_the_page_lists_your_tags_for_anyone_who_can_read(web_client, viewer_headers, fake_service, with_tags):  # noqa: F811
    with_tags(["board", "q3"])
    pub = _make_pub(fake_service, "Board pack")
    text = _page(web_client, viewer_headers, pub["id"])
    section = text.split('id="pd-tags"', 1)[1].split("</section>", 1)[0]
    assert "Your tags" in text and "Only you see your tags." in section
    assert 'data-tag="board"' in section and 'data-tag="q3"' in section
    assert 'href="/artifacts?tags=board"' in section
    assert 'id="pd-tags-input"' in section and 'list="pd-tags-options"' in section
    assert "maxlength" not in section
    assert 'id="pd-tags-live"' in section
    assert text.index('id="pd-tags"') < text.index('id="pd-access"')


def test_the_tags_section_is_there_with_no_tags_yet(web_client, owner_headers, fake_service, with_tags):  # noqa: F811
    with_tags([])
    pub = _make_pub(fake_service, "Board pack")
    assert 'id="pd-tags-input"' in _page(web_client, owner_headers, pub["id"])


def test_a_trashed_artifact_keeps_the_anchor_but_not_the_controls(web_client, owner_headers, fake_service, with_tags):  # noqa: F811
    with_tags(["board"])
    pub = _make_pub(fake_service, "Board pack")
    fake_service.trash(actor={"id": "analyst1"}, artifact_id=pub["id"])
    text = _page(web_client, owner_headers, pub["id"])
    assert 'id="pd-tags"' in text and 'id="pd-tags-input"' not in text


def test_an_account_without_tags_still_lands_on_the_section(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    def unavailable():
        raise RuntimeError("no tags backend")

    monkeypatch.setattr("src.repositories.artifact_user_tags_repo", unavailable)
    pub = _make_pub(fake_service, "Board pack")
    text = _page(web_client, owner_headers, pub["id"])
    section = text.split('id="pd-tags"', 1)[1].split("</section>", 1)[0]
    assert "Tags aren't available for this account." in section or "aren&#39;t available" in section
    assert 'id="pd-tags-input"' not in section


def test_an_empty_tag_list_has_no_whitespace_so_it_collapses(web_client, owner_headers, fake_service, with_tags):  # noqa: F811
    with_tags([])
    pub = _make_pub(fake_service, "Board pack")
    assert 'id="pd-tags-list" aria-label="Your tags"></ul>' in _page(web_client, owner_headers, pub["id"])
