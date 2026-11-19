from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_edit_pg import (  # noqa: F401
    COMPANION,
    EDIT,
    HTML,
    OWNER,
    _artifacts_env,
    _auth,
    _create,
    _editor,
    _one,
    _pg,
    _service,
    _stored,
    fake_store,
    store,
)

pytestmark = pytest.mark.pg_only

ON = {"artifact_agnes_panel", "artifact_viewer", "artifact_content_and_design_separation"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in ON else real(name))
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _copies():
    from src.artifacts.html_working_copies import HtmlWorkingCopies

    return HtmlWorkingCopies(_service())


def _edit(aid: str, *, actor=OWNER, key: str = "wc-1", base: int = 1, ops=None):
    from src.artifacts.artifact_edit import ArtifactEditor

    return ArtifactEditor(_service()).edit(
        actor=actor,
        artifact_id=aid,
        base_version=base,
        ops=EDIT if ops is None else ops,
        idempotency_key=key,
        to="working_copy",
    )


def _publish_v2(aid: str) -> None:
    from src.artifacts.artifact_edit import ArtifactEditor

    ArtifactEditor(_service()).edit(
        actor=OWNER,
        artifact_id=aid,
        base_version=1,
        ops=[{"op": "replace_text", "old": "Q3 revenue", "new": "Q3 results"}],
        idempotency_key="live-1",
    )


def test_an_edit_lands_in_the_working_copy_and_publish_makes_the_version(env):
    c, tok = env
    aid = _create(c, tok)

    first = _edit(aid)
    again = _edit(aid)

    assert (first["target"], first["working_copy_revision"], first["replayed"]) == ("working_copy", 1, False)
    assert again["replayed"] is True and again["working_copy_revision"] == 1
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 1
    assert _service().repo.get(aid)["head_version"] == 1
    copy = _copies().get(actor=OWNER, artifact_id=aid, content=True)
    assert copy["content"]["html"] == HTML.replace("4.1M", "4.3M")
    assert copy["content"]["companion"] == COMPANION.replace("4.1M", "4.3M")

    published = _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=1)

    assert published["published_version"] == 2
    assert _stored(aid, 2, "html_key") == HTML.replace("4.1M", "4.3M")
    assert _one("SELECT count(*) FROM artifact_html_working_copies WHERE artifact_id = :a", a=aid) == 0


def test_another_person_cannot_read_or_publish_someone_elses_working_copy(env):
    c, tok = env
    aid = _create(c, tok)
    _edit(aid)
    other, _ = _editor(aid)

    with pytest.raises(ArtifactError) as read:
        _copies().get(actor=other, artifact_id=aid)
    with pytest.raises(ArtifactError) as publish:
        _copies().publish(actor=other, artifact_id=aid, expected_revision=1)

    assert (read.value.status, read.value.code) == (404, "working_copy_not_found")
    assert (publish.value.status, publish.value.code) == (404, "working_copy_not_found")
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 1


def test_publishing_after_the_head_moved_is_refused_unless_it_overwrites(env):
    c, tok = env
    aid = _create(c, tok)
    _edit(aid)
    _publish_v2(aid)

    with pytest.raises(ArtifactError) as stale:
        _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=1)

    assert (stale.value.status, stale.value.code) == (409, "working_copy_stale")
    assert stale.value.extra["head_version"] == 2
    assert _copies().get(actor=OWNER, artifact_id=aid)["stale"] is True

    forced = _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=1, overwrite=True)

    assert forced["published_version"] == 3 and forced["overwrote"] is True


def test_restore_needs_the_current_revision(env):
    c, tok = env
    aid = _create(c, tok)
    _edit(aid)
    _edit(aid, key="wc-2", ops=[{"op": "replace_text", "old": "Q3 revenue", "new": "Q3 results"}])

    with pytest.raises(ArtifactError) as wrong:
        _copies().restore(actor=OWNER, artifact_id=aid, revision=1, expected_revision=1)

    assert (wrong.value.status, wrong.value.code) == (409, "working_copy_revision_mismatch")
    assert wrong.value.extra["revision"] == 2

    restored = _copies().restore(actor=OWNER, artifact_id=aid, revision=1, expected_revision=2)

    assert restored["working_copy_revision"] == 3
    html = _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["html"]
    assert html == HTML.replace("4.1M", "4.3M")


HOST = "hub.agnes.example.com"
PREVIEW = "/api/artifacts/working-copies"


def test_a_preview_code_belongs_to_the_owner_and_shows_the_removed_words(env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.auth.jwt import create_access_token

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    c, tok = env
    aid = _create(c, tok)
    _edit(aid)
    copy = _copies().get(actor=OWNER, artifact_id=aid)
    other, grant = _editor(aid)
    other_token = _auth(create_access_token("editor1", "editor@test.com"))
    body = {"revision": 1, "vs_revision": 0}

    assert c.post(f"{PREVIEW}/{copy['id']}/preview-code", json=body, headers=other_token).status_code == 404

    minted = c.post(f"{PREVIEW}/{copy['id']}/preview-code", json=body, headers=tok)
    assert minted.status_code == 200, minted.text
    path = minted.json()["url"].split(HOST, 1)[1]
    reader = TestClient(c.app, base_url=f"https://{HOST}")
    page = reader.get(path)

    assert page.status_code == 200
    assert "4.3M" in page.text and '"removed"' in page.text and "4.1M" in page.text
    assert reader.get(path).status_code == 404


def test_the_routes_edit_read_publish_and_a_publish_retry_returns_the_same_version(env):
    c, tok = env
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}"

    edited = c.post(
        f"{url}/edits",
        json={"base_version": 1, "ops": EDIT, "idempotency_key": "r-1", "to": "working_copy"},
        headers=tok,
    )
    shown = c.get(f"{url}/working-copy", headers=tok)
    spans = c.get(f"{url}/versions/1/outline", params={"working_copy": "true"}, headers=tok)
    first = c.post(f"{url}/working-copy/publish", json={"expected_revision": 1}, headers=tok)
    retry = c.post(f"{url}/working-copy/publish", json={"expected_revision": 1}, headers=tok)
    gone = c.get(f"{url}/working-copy", headers=tok)

    assert edited.status_code == 200 and edited.json()["target"] == "working_copy"
    assert shown.status_code == 200
    assert (shown.json()["revision"], shown.json()["stale"], shown.json()["revisions"][0]["revision"]) == (1, False, 1)
    assert any("4.3M" in span["text"] for span in spans.json()["data"])
    assert (first.status_code, first.json()["published_version"], first.json()["replayed"]) == (200, 2, False)
    assert (retry.status_code, retry.json()["published_version"], retry.json()["replayed"]) == (200, 2, True)
    assert gone.status_code == 404
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 2


def test_a_first_edit_reads_the_head_through_the_copy_outline_and_its_undo_returns_to_the_start(env):
    c, tok = env
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}"

    before = c.get(f"{url}/versions/1/outline", params={"working_copy": "true"}, headers=tok)
    span = next(s["id"] for s in before.json()["data"] if "4.1M" in s["text"])
    edited = c.post(
        f"{url}/edits",
        json={
            "base_version": 1,
            "ops": [{"op": "replace_text", "span": span, "new": "EMEA total: 4.3M"}],
            "idempotency_key": "first-1",
            "to": "working_copy",
        },
        headers=tok,
    )
    undone = c.post(f"{url}/working-copy/restore", json={"revision": 0, "expected_revision": 1}, headers=tok)

    assert (before.status_code, before.json()["working_copy_revision"]) == (200, 0)
    assert edited.status_code == 200
    assert undone.status_code == 200 and undone.json()["working_copy_revision"] == 2
    assert _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["html"] == HTML


def test_the_routes_answer_404_to_a_person_without_a_copy_and_when_the_switch_is_off(env, seeded_app_both, monkeypatch):
    c, tok = env
    aid = _create(c, tok)
    _edit(aid)
    url = f"/api/artifacts/{aid}/working-copy"
    admin = _auth(seeded_app_both["admin_token"])

    other_read = c.get(url, headers=admin)
    other_discard = c.delete(url, headers=admin)
    other_publish = c.post(f"{url}/publish", json={"expected_revision": 1}, headers=admin)

    assert {other_read.status_code, other_discard.status_code, other_publish.status_code} == {404}

    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "artifact_agnes_panel" else real(name))
    off = c.get(url, headers=tok)

    assert off.status_code == 404
    assert "artifact_agnes_panel_disabled" in off.text
    assert _copies_exist(aid)


def _copies_exist(aid: str) -> bool:
    return _one("SELECT count(*) FROM artifact_html_working_copies WHERE artifact_id = :a", a=aid) == 1
