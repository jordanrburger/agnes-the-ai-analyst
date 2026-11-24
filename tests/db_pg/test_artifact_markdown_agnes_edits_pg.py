from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_edit_pg import (  # noqa: F401
    OWNER,
    _artifacts_env,
    _auth,
    _editor,
    _one,
    _pg,
    _service,
    fake_store,
    store,
)

pytestmark = pytest.mark.pg_only

ON = {"artifact_agnes_panel", "artifact_viewer", "artifact_content_and_design_separation", "artifact_web_editor"}
MARKDOWN = "# Plan\n\nRevenue grew 12 percent in Q3.\n\nRevenue grew again in Q4.\n"
CHANGE = [{"op": "replace_text", "old": "grew 12 percent", "new": "grew 14 percent"}]
HOST = "hub.agnes.example.com"
PREVIEW = "/api/artifacts/working-copies"


class _WebEditor:
    def __init__(self, features: dict[str, bool]) -> None:
        self.features = features

    def __setitem__(self, key: str, value: bool) -> None:
        assert key == "web_editor"
        self.features["artifact_web_editor"] = value
        from app.instance_config import reset_cache

        reset_cache()


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    from app.instance_config import load_instance_config, reset_cache

    features = {name: True for name in ON}
    base = dict(load_instance_config())
    monkeypatch.setattr(
        "app.instance_config.load_instance_config",
        lambda: {**base, "features": {**(base.get("features") or {}), **features}},
    )
    reset_cache()
    state = _WebEditor(features)
    yield seeded_app_both["client"], _auth(seeded_app_both["analyst_token"]), state
    reset_cache()


def _artifact(c, tok) -> str:
    made = c.post("/api/artifacts", json={"markdown": MARKDOWN}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _edit(aid: str, *, actor=OWNER, key: str = "md-1", base: int = 1, ops=None, turn: str | None = "t1"):
    from src.artifacts.artifact_edit import ArtifactEditor

    return ArtifactEditor(_service()).edit(
        actor=actor,
        artifact_id=aid,
        base_version=base,
        ops=CHANGE if ops is None else ops,
        idempotency_key=key,
        to="working_copy",
        chat_session_id="s1" if turn else None,
        turn_id=turn,
    )


def _copies():
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies

    return AgnesWorkingCopies(_service())


def test_an_edit_on_a_markdown_page_lands_in_the_draft_and_publish_makes_the_version(env):
    c, tok, _ = env
    aid = _artifact(c, tok)

    first = _edit(aid)
    again = _edit(aid)

    assert (first["working_copy_revision"], first["replayed"], again["replayed"]) == (2, False, True)
    assert again["working_copy_revision"] == 2 and first["receipt"]["kind"] == "markdown"
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 1
    copy = _copies().get(actor=OWNER, artifact_id=aid, content=True)
    assert (copy["kind"], copy["stale"], copy["readers_see_version"]) == ("markdown", False, 1)
    assert copy["content"]["markdown"] == MARKDOWN.replace("12 percent", "14 percent")
    assert (copy["changes"]["text"], copy["changes"]["formatting"]) == (1, 0)
    assert [(turn["before_revision"], turn["after_revision"], turn["clean"]) for turn in copy["turns"]] == [
        (1, 2, True)
    ]
    with pytest.raises(ArtifactError) as ambiguous:
        _edit(aid, key="md-2", ops=[{"op": "replace_text", "old": "Revenue grew", "new": "Sales grew"}])
    assert (ambiguous.value.status, ambiguous.value.code) == (409, "text_ambiguous")

    published = _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=2)

    assert published["published_version"] == 2
    assert _service().read_source(aid, 2)[1] == MARKDOWN.replace("12 percent", "14 percent")
    assert _service().repo.get_version(aid, 2)["note"] == "Edited with Agnes: changed \u201c12\u201d to \u201c14\u201d"
    with pytest.raises(ArtifactError) as gone:
        _copies().get(actor=OWNER, artifact_id=aid)
    assert gone.value.code == "working_copy_not_found"


def _type(c, tok, copy_id: str, text: str, expected: int):
    return c.put(
        f"/api/artifacts/working-copies/{copy_id}",
        json={"markdown": text, "title": "Plan", "mode": "document", "expected_revision": expected},
        headers=tok,
    )


def test_undo_returns_to_the_text_before_the_edit_and_never_erases_typing_done_after_it(env):
    c, tok, _ = env
    aid = _artifact(c, tok)
    url = f"/api/artifacts/{aid}"
    _edit(aid)
    copy = c.get(f"{url}/working-copy", headers=tok).json()
    edited = MARKDOWN.replace("12 percent", "14 percent")

    undone = c.post(f"{url}/working-copy/restore", json={"revision": 1, "expected_revision": 2}, headers=tok)

    assert undone.status_code == 200, undone.text
    assert _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["markdown"] == MARKDOWN
    assert copy["has_changes"] is True
    assert c.get(f"{url}/working-copy", headers=tok).json()["has_changes"] is False

    again = _edit(aid, key="md-again")
    assert again["working_copy_revision"] == 4
    typed = _type(c, tok, copy["id"], edited + "\nTyped by hand.\n", 4)
    stale = c.post(f"{url}/working-copy/restore", json={"revision": 3, "expected_revision": 4}, headers=tok)
    refused = c.post(f"{url}/working-copy/restore", json={"revision": 3, "expected_revision": 5}, headers=tok)

    assert typed.status_code == 200, typed.text
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "working_copy_revision_mismatch")
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "working_copy_changed_since")
    kept = _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["markdown"]
    assert kept.endswith("Typed by hand.\n")


def test_a_markdown_draft_needs_manage_access_and_belongs_to_its_owner(env):
    c, tok, _ = env
    aid = _artifact(c, tok)
    other, grant = _editor(aid)
    grant({"editor1": "contribute"})

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, actor=other)
    grant({"editor1": "manage"})
    _edit(aid)
    with pytest.raises(ArtifactError) as foreign:
        _copies().get(actor=other, artifact_id=aid)

    assert (refused.value.status, refused.value.code) == (403, "insufficient_level")
    assert (foreign.value.status, foreign.value.code) == (404, "working_copy_not_found")


def test_a_prompt_free_edit_on_a_markdown_page_also_needs_the_web_editor(env):
    from app.chat import approval_policy

    c, tok, state = env
    aid = _artifact(c, tok)
    owner = {"id": "analyst1", "email": "analyst@test.com"}
    mine = {"artifact_id": aid, "to": "working_copy"}

    assert approval_policy.skips_working_copy_edit(mine, owner, aid)
    state["web_editor"] = False
    assert not approval_policy.skips_working_copy_edit(mine, owner, aid)


def test_the_edit_log_of_a_draft_changes_only_on_the_expected_revision_and_keeps_thirty(env):
    from src.repositories import artifact_working_copies_repo

    c, tok, _ = env
    aid = _artifact(c, tok)
    repo = artifact_working_copies_repo()
    copy = c.post(PREVIEW, json={"artifact_id": aid}, headers=tok).json()

    def write(expected: int, text: str):
        return repo.update_with_edit(
            copy["id"], "analyst1", expected_revision=expected, title="Plan", markdown=text, mode="document", edit={}
        )

    assert write(5, "# stale") is None
    for number in range(1, 36):
        assert write(number, f"# Plan {number}")["revision"] == number + 1
    kept = [row["revision"] for row in repo.list_edits(copy["id"])]

    assert len(kept) == 30 and kept[0] == 36 and kept[-1] == 7
    assert repo.edit_before(copy["id"], 35)["markdown_before"] == "# Plan 34"


def test_a_preview_with_an_earlier_revision_shows_the_removed_words(env, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    c, tok, _ = env
    aid = _artifact(c, tok)
    _edit(aid)
    copy = _copies().get(actor=OWNER, artifact_id=aid)

    minted = c.post(f"{PREVIEW}/{copy['id']}/preview-code", json={"revision": 2, "vs_revision": 1}, headers=tok)
    assert minted.status_code == 200, minted.text
    path = minted.json()["url"].split(HOST, 1)[1]
    reader = TestClient(c.app, base_url=f"https://{HOST}")
    page = reader.get(path)
    missing = c.post(f"{PREVIEW}/{copy['id']}/preview-code", json={"revision": 2, "vs_revision": 9}, headers=tok)

    assert page.status_code == 200
    assert "14 percent" in page.text and '"removed"' in page.text and "12" in page.text
    assert missing.status_code == 404
    assert reader.get(path).status_code == 404


def _child_draft(copy_id: str, title: str = "Pending page") -> dict:
    from src.repositories import artifact_working_copies_repo

    return artifact_working_copies_repo().create_child(
        working_copy_id=f"child-{title}".replace(" ", "-"),
        owner_user_id="analyst1",
        parent_working_copy_id=copy_id,
        planned_page_id="ap_" + "a" * 32,
        title=title,
        markdown=f"# {title}\n",
    )


def test_an_edit_after_a_newer_version_keeps_the_page_drafts_under_the_draft(env):
    from src.repositories import artifact_working_copies_repo

    c, tok, _ = env
    aid = _artifact(c, tok)
    copy = c.post(PREVIEW, json={"artifact_id": aid}, headers=tok).json()
    _child_draft(copy["id"])
    newer = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"markdown": MARKDOWN + "\nAdded later.\n", "base_version": 1},
        headers=tok,
    )
    assert newer.status_code in (200, 201), newer.text

    answer = _edit(aid, base=2)

    repo = artifact_working_copies_repo()
    assert answer["working_copy_revision"] >= 2
    assert repo.count_children(copy["id"]) == 1
    assert repo.get(copy["id"])["base_version"] == 2
    assert "Added later" in _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["markdown"]


def test_publishing_from_the_panel_is_refused_while_page_drafts_are_pending(env):
    c, tok, _ = env
    aid = _artifact(c, tok)
    _edit(aid)
    copy = _copies().get(actor=OWNER, artifact_id=aid)
    _child_draft(copy["id"])

    with pytest.raises(ArtifactError) as refused:
        _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=2)

    assert (refused.value.status, refused.value.code) == (409, "working_copy_has_pages")
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 1


def test_publishing_from_the_editor_clears_the_edit_log(env):
    from src.repositories import artifact_working_copies_repo

    c, tok, _ = env
    aid = _artifact(c, tok)
    _edit(aid)
    copy = _copies().get(actor=OWNER, artifact_id=aid)
    assert len(copy["revisions"]) == 1

    published = c.post(f"/api/artifacts/working-copies/{copy['id']}/publish", json={"revision": 2}, headers=tok)

    assert published.status_code == 200, published.text
    assert artifact_working_copies_repo().list_edits(copy["id"]) == []


def test_the_comment_list_marks_a_passage_whose_text_changed_since_the_comment(env):
    c, tok, _ = env
    aid = _artifact(c, tok)
    made = c.post(
        f"/api/artifacts/{aid}/comments",
        json={"body": "why?", "selector": {"exact": "grew 12 percent"}, "version": 1},
        headers=tok,
    )
    assert made.status_code == 201, made.text
    before = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()["data"][0]
    _edit(aid)
    _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=2)
    after = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()["data"][0]

    assert (before["anchor_stale"], after["anchor_stale"]) == (False, True)
