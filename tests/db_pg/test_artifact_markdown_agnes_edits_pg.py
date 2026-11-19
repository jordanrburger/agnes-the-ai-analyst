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


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    from app import switches

    real = switches.switch_value
    state = {"web_editor": True}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["web_editor"] if name == "artifact_web_editor" else True if name in ON else real(name),
    )
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"]), state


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
    assert [(turn["before_revision"], turn["after_revision"], turn["clean"]) for turn in copy["turns"]] == [
        (1, 2, True)
    ]
    with pytest.raises(ArtifactError) as ambiguous:
        _edit(aid, key="md-2", ops=[{"op": "replace_text", "old": "Revenue grew", "new": "Sales grew"}])
    assert (ambiguous.value.status, ambiguous.value.code) == (409, "text_ambiguous")

    published = _copies().publish(actor=OWNER, artifact_id=aid, expected_revision=2)

    assert published["published_version"] == 2
    assert _service().read_source(aid, 2)[1] == MARKDOWN.replace("12 percent", "14 percent")
    with pytest.raises(ArtifactError) as gone:
        _copies().get(actor=OWNER, artifact_id=aid)
    assert gone.value.code == "working_copy_not_found"


def test_undo_returns_to_the_text_before_the_edit_unless_the_draft_moved_on(env):
    c, tok, _ = env
    aid = _artifact(c, tok)
    url = f"/api/artifacts/{aid}"
    _edit(aid)
    copy = c.get(f"{url}/working-copy", headers=tok).json()
    typed = c.put(
        f"/api/artifacts/working-copies/{copy['id']}",
        json={
            "markdown": MARKDOWN.replace("12 percent", "14 percent") + "\nTyped by hand.\n",
            "title": "Plan",
            "mode": "document",
            "expected_revision": 2,
        },
        headers=tok,
    )

    stale = c.post(f"{url}/working-copy/restore", json={"revision": 1, "expected_revision": 2}, headers=tok)
    undone = c.post(f"{url}/working-copy/restore", json={"revision": 1, "expected_revision": 3}, headers=tok)

    assert typed.status_code == 200, typed.text
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "working_copy_revision_mismatch")
    assert undone.status_code == 200, undone.text
    assert _copies().get(actor=OWNER, artifact_id=aid, content=True)["content"]["markdown"] == MARKDOWN
    assert copy["has_changes"] is True
    assert c.get(f"{url}/working-copy", headers=tok).json()["has_changes"] is False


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
