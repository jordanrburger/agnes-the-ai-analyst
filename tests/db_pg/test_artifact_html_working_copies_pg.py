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
    assert (copy["head_pinned"], copy["readers_see_version"]) == (False, 1)
    assert first["receipt"]["summary"] == (
        "Changed \u201cEMEA total: 4.1M\u201d to \u201cEMEA total: 4.3M\u201d. Only you see this until you publish."
    )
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


def test_everything_is_refused_while_the_switch_is_off(env, monkeypatch):
    from app import switches
    from app.chat import approval_policy

    c, tok = env
    aid = _create(c, tok)
    _edit(aid)

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "artifact_agnes_panel" else real(name))
    off = c.get(f"/api/artifacts/{aid}/working-copy", headers=tok)

    assert off.status_code == 404
    assert "artifact_agnes_panel_disabled" in off.text
    assert not approval_policy.skips_working_copy_edit(
        {"artifact_id": aid, "to": "working_copy"}, {"id": "analyst1", "email": "analyst@test.com"}, aid
    )


def test_a_working_copy_needs_manage_access(env):
    c, tok = env
    aid = _create(c, tok)
    other, grant = _editor(aid)
    grant({"editor1": "contribute"})

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, actor=other)

    assert (refused.value.status, refused.value.code) == (403, "insufficient_level")
    assert _one("SELECT count(*) FROM artifact_html_working_copies WHERE artifact_id = :a", a=aid) == 0


def test_a_retry_never_reports_a_publish_of_another_copy_as_its_own(env):
    c, tok = env
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}"
    _edit(aid)
    first_id = c.get(f"{url}/working-copy", headers=tok).json()["id"]
    first = c.post(
        f"{url}/working-copy/publish", json={"expected_revision": 1, "working_copy_id": first_id}, headers=tok
    )
    retry = c.post(
        f"{url}/working-copy/publish", json={"expected_revision": 1, "working_copy_id": first_id}, headers=tok
    )
    _edit(aid, key="wc-2", base=2, ops=[{"op": "replace_text", "old": "Q3 revenue", "new": "Q3 results"}])
    second_id = c.get(f"{url}/working-copy", headers=tok).json()["id"]
    c.delete(f"{url}/working-copy", headers=tok)
    lost = c.post(
        f"{url}/working-copy/publish", json={"expected_revision": 1, "working_copy_id": second_id}, headers=tok
    )
    bare = c.post(f"{url}/working-copy/publish", json={"expected_revision": 1}, headers=tok)

    assert (first.status_code, first.json()["published_version"], first.json()["replayed"]) == (200, 2, False)
    assert (retry.status_code, retry.json()["published_version"], retry.json()["replayed"]) == (200, 2, True)
    assert (lost.status_code, bare.status_code) == (404, 404)
    assert _service().repo.get_version(aid, 2)["note"] == "Edited: changed \u201c4.1M\u201d to \u201c4.3M\u201d"


def test_a_prompt_free_working_copy_edit_is_for_a_manager_on_the_bound_artifact_only(env):
    from app.chat import approval_policy

    c, tok = env
    aid = _create(c, tok)
    other_aid = _create(c, tok)
    editor, grant = _editor(aid)
    owner = {"id": "analyst1", "email": "analyst@test.com"}
    contributor = {**editor, "email": "editor@test.com"}
    mine = {"artifact_id": aid, "to": "working_copy"}

    assert approval_policy.skips_working_copy_edit(mine, owner, aid)
    assert approval_policy.skips_working_copy_edit(mine, contributor, aid)
    assert not approval_policy.skips_working_copy_edit({"artifact_id": aid}, owner, aid)
    assert not approval_policy.skips_working_copy_edit({"artifact_id": aid, "to": "version"}, owner, aid)
    assert not approval_policy.skips_working_copy_edit({**mine, "artifact_id": other_aid}, owner, aid)
    assert not approval_policy.skips_working_copy_edit(mine, owner, None)
    grant({"editor1": "contribute"})
    assert not approval_policy.skips_working_copy_edit(mine, contributor, aid)


def test_undoing_an_earlier_change_keeps_a_later_one_unless_it_edits_the_same_text(env):
    c, tok = env
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}/working-copy/restore"
    _edit(aid, key="a")
    _edit(aid, key="b", ops=[{"op": "replace_text", "old": "Q3 revenue", "new": "Q3 results"}])

    undone = c.post(url, json={"revision": 0, "expected_revision": 2, "only": 1}, headers=tok)

    assert undone.status_code == 200, undone.text
    copy = _copies().get(actor=OWNER, artifact_id=aid, content=True)
    assert "EMEA total: 4.1M" in copy["content"]["html"] and "Q3 results" in copy["content"]["html"]
    newest = max(copy["revisions"], key=lambda r: r["revision"])
    assert newest["undid"] == 1 and newest["restored_from"] is None
    assert undone.json()["receipt"]["undid_from"] == 0
    assert undone.json()["receipt"]["summary"] == "Undid one change. Later changes are kept."

    _edit(aid, key="c", ops=[{"op": "replace_text", "old": "Q3 results", "new": "Q3 numbers"}])
    overlap = c.post(url, json={"revision": 1, "expected_revision": 4, "only": 2}, headers=tok)

    assert overlap.status_code == 409
    assert overlap.json()["detail"]["error"] == "working_copy_undo_overlaps"


def test_a_turn_a_later_change_overlaps_reads_as_not_undoable_up_front(env):
    from src.artifacts.artifact_edit import ArtifactEditor

    c, tok = env
    aid = _create(c, tok)

    def turn(key: str, old: str, new: str) -> None:
        ArtifactEditor(_service()).edit(
            actor=OWNER,
            artifact_id=aid,
            base_version=1,
            ops=[{"op": "replace_text", "old": old, "new": new}],
            idempotency_key=key,
            to="working_copy",
            chat_session_id="s1",
            turn_id=key,
        )

    turn("t1", "EMEA total: 4.1M", "EMEA total: 4.3M")
    turn("t2", "Q3 revenue", "Q3 results")
    apart = {t["turn_id"]: t.get("undoable") for t in _copies().get(actor=OWNER, artifact_id=aid)["turns"]}
    turn("t3", "EMEA total: 4.3M", "EMEA total: 4.5M")
    after = {t["turn_id"]: t.get("undoable") for t in _copies().get(actor=OWNER, artifact_id=aid)["turns"]}

    assert apart == {"t1": True, "t2": None}
    assert after == {"t1": False, "t2": True, "t3": None}


def test_my_unpublished_changes_list_html_changes_until_they_are_discarded(env):
    c, tok = env
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}"

    first = _edit(aid)
    listed = c.get("/api/artifacts/working-copies", headers=tok)
    small = c.get("/api/artifacts/working-copies", params={"limit": 2}, headers=tok)
    assert len(small.json()["data"]) <= 2
    replaced = c.post(
        f"{url}/working-copy/restore",
        json={"revision": 0, "expected_revision": 1, "working_copy_id": "another-copy"},
        headers=tok,
    )
    assert replaced.status_code == 404, replaced.text
    restored = c.post(
        f"{url}/working-copy/restore",
        json={"revision": 0, "expected_revision": 1, "working_copy_id": first["working_copy_id"]},
        headers=tok,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["working_copy_id"] == first["working_copy_id"]
    back = c.get("/api/artifacts/working-copies", headers=tok)
    _edit(aid, key="again", base=1)
    c.delete(f"{url}/working-copy", headers=tok)
    gone = c.get("/api/artifacts/working-copies", headers=tok)

    assert listed.status_code == 200, listed.text
    rows = [r for r in listed.json()["data"] if r["kind"] == "html"]
    assert [(r["artifact_id"], r["artifact_title"] is not None, r["revision"]) for r in rows] == [(aid, True, 1)]
    assert not [r for r in back.json()["data"] if r["kind"] == "html"]
    assert not [r for r in gone.json()["data"] if r["kind"] == "html"]

    others = [_create(c, tok) for _ in range(3)]
    for n, other in enumerate(others):
        _edit(other, key=f"page-{n}")
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        page = c.get("/api/artifacts/working-copies", params=params, headers=tok).json()
        seen += [r["artifact_id"] for r in page["data"] if r.get("kind") == "html"]
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert sorted(seen) == sorted(others)


def test_r11_publishing_a_working_copy_keeps_a_cleared_summary_cleared(env):
    from src.artifacts.artifact_edit import ArtifactEditor

    c, tok = env
    aid = _create(c, tok)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="First", keywords=["alpha"])
    ArtifactEditor(_service()).edit(
        actor=OWNER,
        artifact_id=aid,
        base_version=1,
        ops=[{"op": "set_meta", "summary": ""}],
        idempotency_key="clear",
    )
    _edit(aid, base=2)

    published = _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=1)

    row = _service().repo.get_version(aid, published["published_version"])
    assert (published["published_version"], row["summary"], row["summary_source"]) == (3, None, "cleared")
    assert list(row["keywords"]) == ["alpha"]
    assert _service().repo.set_llm_summary(aid, 3, summary="Model gist", keywords=["model"]) is False
