"""Artifact pages — fixes from the product owner's user test (2026-09-23).

The Comments intro says who sees what (a Commenter who sees only their own
comments is told so), trashed rows carry a Restore button, the detail page
restores through a labelled button, and every section opens or folds at
once. Same faked-service fixtures as `tests/test_artifacts_web.py`.
"""

from __future__ import annotations

from pathlib import Path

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

_OWN_NOTICE = "Only Editors see every comment here; you see your own."


def _comments(text: str) -> str:
    return text.split('id="pd-comments"', 1)[1].split("</section>", 1)[0]


def _tag_with(text: str, marker: str) -> str:
    """The opening tag carrying `marker`."""
    before, after = text.split(marker, 1)
    return before.rsplit("<", 1)[1] + marker + after.split(">", 1)[0]


# -- comments intro ------------------------------------------------------------


def test_a_reader_who_sees_only_their_own_comments_is_told_so(web_client, viewer_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Private comments")
    fake_repo.update_settings(pub["id"], comments_visible=False)
    section = _comments(web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text)
    assert _OWN_NOTICE in section
    assert " hidden" not in _tag_with(section, "data-pd-comment-scope-own")
    # It does not also claim the list holds everyone's comments.
    assert " hidden" in _tag_with(section, "data-pd-comment-scope-all")
    # They may comment (comments are open to readers by default).
    assert " hidden" not in _tag_with(section, "data-pd-comment-invite")
    assert " hidden" in _tag_with(section, "data-pd-comment-closed")


def test_with_comments_visible_to_everyone_a_reader_sees_them_all(web_client, viewer_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Open comments")
    section = _comments(web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text)
    assert " hidden" in _tag_with(section, "data-pd-comment-scope-own")
    assert " hidden" not in _tag_with(section, "data-pd-comment-scope-all")
    assert "Comments from everyone who works on this artifact." in section


def test_a_reader_who_may_not_comment_is_told_so(web_client, viewer_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Closed comments")
    fake_repo.update_settings(pub["id"], comments_open=False)
    section = _comments(web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text)
    assert " hidden" in _tag_with(section, "data-pd-comment-invite")
    assert " hidden" not in _tag_with(section, "data-pd-comment-closed")
    assert "Your access lets you read this artifact but not comment on it." in section


def test_an_editor_gets_the_editor_intro_and_no_own_notice(web_client, owner_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Editor view")
    fake_repo.update_settings(pub["id"], comments_visible=False)
    section = _comments(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text)
    assert "Fold them into a new version" in section
    assert "only Editors see every comment" in section
    assert _OWN_NOTICE not in section and "Comments from everyone" not in section


def test_the_script_reapplies_the_scope_from_the_api():
    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
    assert '"[data-pd-comment-scope-own]"' in js and 'body.scope !== "own"' in js
    assert '"[data-pd-comment-closed]"' in js


# -- restore -----------------------------------------------------------------------


def test_trash_rows_carry_a_restore_button_for_whoever_may_restore(
    web_client,
    owner_headers,
    viewer_headers,
    fake_service,
    fake_repo,  # noqa: F811
):
    pub = _make_pub(fake_service, "Binned doc")
    fake_repo.update_settings(pub["id"], status="trashed")
    mine = web_client.get("/artifacts?status=trashed", headers=owner_headers).text
    assert f'data-restore-artifact="{pub["id"]}"' in mine and ">Restore</button>" in mine
    # A reader of someone else's trashed artifact may not restore it.
    theirs = web_client.get("/artifacts?status=trashed", headers=viewer_headers).text
    assert "data-restore-artifact" not in theirs
    js = Path("app/web/static/js/artifacts_list.js").read_text(encoding="utf-8")
    assert '"/restore"' in js and "tr.remove()" in js


def test_detail_page_restores_through_a_labelled_button(web_client, owner_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Restore me")
    fake_repo.update_settings(pub["id"], status="trashed")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert '<button type="button" class="btn btn-primary" id="pd-restore" data-pd-restore>Restore from trash</button>' in text
    assert text.count('id="pd-restore"') == 1
    assert text.count("data-pd-restore") == 2  # the header's button and its copy in the sticky title bar
    # Not offered on a live artifact.
    live = _make_pub(fake_service, "Live doc")
    assert 'id="pd-restore"' not in web_client.get(f"/artifacts/{live['id']}", headers=owner_headers).text


# -- sections -----------------------------------------------------------------------


def test_every_section_opens_or_folds_at_once(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Many sections")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert 'data-sections-all="open">Expand all</button>' in text
    assert 'data-sections-all="closed">Collapse all</button>' in text
    js = Path("app/web/static/js/detail_sections.js").read_text(encoding="utf-8")
    assert "setAll: setAll" in js and "[data-sections-all]" in js


def test_panels_keep_all_four_edges():
    css = Path("app/web/static/css/detail-page.css").read_text(encoding="utf-8")
    rule = css.split(".detail--panels .detail-main > .detail-section + .detail-section {", 1)[1].split("}", 1)[0]
    assert "border-top: 1px solid var(--ds-border)" in rule
