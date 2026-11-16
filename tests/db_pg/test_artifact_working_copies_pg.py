from __future__ import annotations

import base64
import json
import threading
from io import BytesIO

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from PIL import Image

from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from tests._wait import wait_until
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
MAIN = "https://agnes.example.com"
BASE = "/api/artifacts/working-copies"


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, store):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", MAIN)


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "artifact_web_editor" else real(name)
    )
    return state


@pytest.fixture
def env(state_backend, seeded_app_both, switch):
    return {
        "c": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "other": _auth(_other_user(state_backend)),
    }


def _new(env, markdown="# Plan\n\nfirst draft", title="Plan") -> dict:
    r = env["c"].post(BASE, json={"title": title}, headers=env["owner"])
    assert r.status_code == 201, r.text
    wc = r.json()
    saved = _save(env, wc, markdown=markdown, title=title)
    assert saved.status_code == 200, saved.text
    return saved.json()


def _save(env, wc, *, markdown, title=None, mode="document", who="owner"):
    return env["c"].put(
        f"{BASE}/{wc['id']}",
        json={
            "markdown": markdown,
            "title": wc["title"] if title is None else title,
            "mode": mode,
            "expected_revision": wc["revision"],
        },
        headers=env[who],
    )


def _publish(env, wc, **extra):
    return env["c"].post(f"{BASE}/{wc['id']}/publish", json={"revision": wc["revision"], **extra}, headers=env["owner"])


def _publish_as(env, wc, who):
    return env["c"].post(f"{BASE}/{wc['id']}/publish", json={"revision": wc["revision"]}, headers=env[who])


def _version_count(artifact_id: str) -> int:
    from src.repositories import artifacts_repo

    return len(artifacts_repo().list_versions(artifact_id, states=("live", "reserved")))


def test_repository_update_is_one_atomic_compare_and_set(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    repo = artifact_working_copies_repo()
    results: list = []
    barrier = threading.Barrier(8)

    def attempt(n: int) -> None:
        barrier.wait()
        results.append(
            repo.update_if_revision(
                wc["id"], "analyst1", expected_revision=wc["revision"], title="t", markdown=f"# {n}", mode="document"
            )
        )

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(r is not None for r in results) == 1
    assert repo.get(wc["id"])["revision"] == wc["revision"] + 1


def test_stale_save_is_refused_with_the_current_revision(env):
    wc = _new(env)
    first = _save(env, wc, markdown="# Plan\n\nsecond")
    assert first.status_code == 200 and first.json()["revision"] == wc["revision"] + 1
    assert "markdown" not in first.json()
    stale = _save(env, wc, markdown="# Plan\n\nlost")
    assert stale.status_code == 409
    assert stale.json()["detail"]["error"] == "stale_revision"
    assert stale.json()["detail"]["current_revision"] == first.json()["revision"]


def test_publish_retry_returns_the_same_version_and_never_publishes_twice(env):
    wc = _new(env)
    first = _publish(env, wc)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["version"] == 1 and body["pinned"] is False and body["url"].endswith(body["share_id"])

    again = _publish(env, wc)
    assert again.status_code == 200 and again.json()["version"] == 1
    assert again.json()["artifact_id"] == body["artifact_id"]

    from src.repositories import artifact_working_copies_repo

    with artifact_working_copies_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET artifact_id = NULL, base_version = NULL, "
                "published_revision = NULL, published_version = NULL WHERE id = :id"
            ),
            {"id": wc["id"]},
        )
    lost_receipt = _publish(env, wc)
    assert lost_receipt.status_code == 200
    assert lost_receipt.json()["artifact_id"] == body["artifact_id"] and lost_receipt.json()["version"] == 1
    assert _version_count(body["artifact_id"]) == 1
    receipt = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()
    assert receipt["artifact_id"] == body["artifact_id"] and receipt["published_version"] == 1

    moved = _save(env, receipt, markdown="# Plan\n\nlater")
    assert moved.status_code == 200
    retried_old_revision = env["c"].post(
        f"{BASE}/{wc['id']}/publish", json={"revision": wc["revision"]}, headers=env["owner"]
    )
    assert retried_old_revision.status_code == 200 and retried_old_revision.json()["version"] == 1
    assert _version_count(body["artifact_id"]) == 1


def test_publish_reports_a_hidden_google_embed_from_this_write_only(env, monkeypatch):
    from app import switches

    patched = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_embeds" else patched(name))
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    assert c.patch(f"/api/artifacts/{pub['id']}", json={"form_responses": True}, headers=owner).status_code == 200
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    sheet = "https://docs.google.com/spreadsheets/d/" + "1" * 44 + "/edit"
    saved = _save(env, wc, markdown=f"# Memo\n\n[Budget]({sheet}){{embed}}\n").json()
    first = _publish(env, saved)
    assert first.status_code == 200, first.text
    assert [notice["code"] for notice in first.json()["notices"]] == ["embeds_google_hidden"]
    retried = _publish(env, saved)
    assert retried.status_code == 200 and retried.json()["version"] == first.json()["version"]
    assert retried.json()["notices"] == []


def test_publish_of_an_older_revision_that_never_published_is_stale(env):
    wc = _new(env)
    _save(env, wc, markdown="# Plan\n\nnewer")
    stale = _publish(env, wc)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_revision"


def test_publish_runs_while_a_reserved_version_with_the_token_exists_as_in_progress(env):
    from src.artifacts.working_copies import publish_token
    from src.repositories import artifacts_repo

    wc = _new(env)
    first = _publish(env, wc).json()
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET state = 'reserved' WHERE artifact_id = :a AND number = 1"),
            {"a": first["artifact_id"]},
        )
    assert repo.find_version_by_publish_token(publish_token(wc["id"], wc["revision"]))["state"] == "reserved"
    stuck = _publish(env, wc)
    assert stuck.status_code == 409 and stuck.json()["detail"]["error"] == "publish_in_progress"


def test_editing_an_existing_artifact_seeds_the_source_and_surfaces_base_not_head(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1 text", "summary": "kept"}, headers=owner).json()
    opened = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner)
    assert opened.status_code == 201, opened.text
    wc = opened.json()
    assert wc["markdown"].startswith("# Memo") and wc["base_version"] == 1 and wc["pinned"] is False
    again = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner)
    assert again.status_code == 200 and again.json()["id"] == wc["id"]

    newer = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Memo\n\nv2 text", "base_version": 1}, headers=owner
    )
    assert newer.status_code == 201
    saved = _save(env, wc, markdown="# Memo\n\nmy edit").json()
    refused = _publish(env, saved)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "base_not_head" and refused.json()["detail"]["head_version"] == 2
    assert env["c"].get(f"{BASE}/{wc['id']}", headers=owner).json()["markdown"] == "# Memo\n\nmy edit"


def test_the_viewer_says_when_the_caller_has_unpublished_changes(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    url = f"/api/artifacts/{pub['id']}?include=viewer"

    def draft_at() -> str | None:
        return c.get(url, headers=owner).json()["viewer"]["edit"]["draft_saved_at"]

    assert draft_at() is None
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    assert draft_at() is None
    saved = _save(env, wc, markdown="# Memo\n\nmy edit").json()
    assert draft_at() is not None
    assert _publish(env, saved).status_code == 200
    assert draft_at() is None


def test_publish_of_an_existing_artifact_copies_the_summary_unless_told_otherwise(env):
    c, owner = env["c"], env["owner"]
    pub = c.post(
        "/api/artifacts", json={"markdown": "# Memo\n\nv1", "summary": "kept", "keywords": ["a"]}, headers=owner
    )
    pub = pub.json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    saved = _save(env, wc, markdown="# Memo\n\nv2").json()
    assert _publish(env, saved).status_code == 200
    v2 = c.get(f"/api/artifacts/{pub['id']}/versions/2", headers=owner).json()
    assert v2["summary"] == "kept" and v2["keywords"] == ["a"]

    saved = _save(env, saved, markdown="# Memo\n\nv3").json()
    assert _publish(env, saved, summary="", keywords=[]).status_code == 200
    v3 = c.get(f"/api/artifacts/{pub['id']}/versions/3", headers=owner).json()
    assert not v3["summary"] and not v3["keywords"]


def test_publish_inherits_the_tags_edited_after_the_copy_was_opened(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1", "keywords": ["alpha"]}, headers=owner).json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    saved = _save(env, wc, markdown="# Memo\n\nv2").json()
    edit = c.patch(f"/api/artifacts/{pub['id']}/versions/1/summary", json={"keywords": ["beta"]}, headers=owner)
    assert edit.status_code == 200
    assert _publish(env, saved).status_code == 200
    assert c.get(f"/api/artifacts/{pub['id']}/versions/2", headers=owner).json()["keywords"] == ["beta"]


def test_a_pinned_head_seeds_from_the_newest_live_version_and_says_so(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    c.post(f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Memo\n\nv2", "base_version": 1}, headers=owner)
    assert (
        c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "pinned", "number": 1}, headers=owner).status_code
        == 200
    )
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    assert "v2" in wc["markdown"] and wc["base_version"] == 2 and wc["pinned"] is True
    published = _publish(env, _save(env, wc, markdown="# Memo\n\nv3").json())
    assert published.status_code == 200
    assert (
        published.json()["version"] == 3
        and published.json()["head_version"] == 1
        and published.json()["pinned"] is True
    )


@pytest.mark.parametrize("redesign_enabled", [False, True])
def test_final_editing_follows_rollout_and_trash_still_refuses_publishing(env, monkeypatch, redesign_enabled):
    from app import switches

    original = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: redesign_enabled if name == "artifact_settings_redesign" else original(name),
    )
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()

    assert c.patch(f"/api/artifacts/{pub['id']}", json={"status": "final"}, headers=owner).status_code == 200
    saved = _save(env, wc, markdown="# Memo\n\nedit while final")
    assert saved.status_code == 200, saved.text
    wc = saved.json()
    published = _publish(env, wc)
    existing = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner)
    if redesign_enabled:
        assert published.status_code == 200, published.text
        assert published.json()["head_version"] == 2
        assert existing.status_code == 200, existing.text
        wc = existing.json()
        assert c.get(f"/api/artifacts/{pub['id']}", headers=owner).json()["status"] == "final"
    else:
        assert published.json()["detail"]["error"] == "finalized"
        assert existing.status_code == 409 and existing.json()["detail"]["error"] == "finalized"

    assert c.patch(f"/api/artifacts/{pub['id']}", json={"status": "draft"}, headers=owner).status_code == 200
    assert c.delete(f"/api/artifacts/{pub['id']}", headers=owner).status_code == 204
    saved = _save(env, wc, markdown="# Memo\n\nedit while trashed")
    assert saved.status_code == 200, saved.text
    assert _publish(env, saved.json()).json()["detail"]["error"] == "invalid_state"


def test_losing_access_to_the_artifact_hides_the_working_copy(env):
    from src.repositories import artifacts_repo

    c, owner, other = env["c"], env["owner"], env["other"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=other).json()
    assert c.get(f"{BASE}/{wc['id']}", headers=other).status_code == 200
    assert [w["id"] for w in c.get(BASE, headers=other).json()["data"]] == [wc["id"]]

    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {}, actor_id="analyst1")
    hidden = c.get(f"{BASE}/{wc['id']}", headers=other)
    assert hidden.status_code == 404 and hidden.json()["detail"]["error"] == "working_copy_not_found"
    assert _save(env, wc, markdown="# Memo\n\nafter revoke", who="other").status_code == 404
    assert (
        c.post(f"{BASE}/{wc['id']}/preview-code", json={"revision": wc["revision"]}, headers=other).status_code == 404
    )
    assert _publish_as(env, wc, "other").status_code == 404
    listed = c.get(BASE, headers=other).json()["data"]
    assert len(listed) == 1 and listed[0]["id"] == wc["id"] and listed[0]["access_lost"] is True
    assert listed[0]["title"] == "" and listed[0]["artifact_id"] is None
    assert c.delete(f"{BASE}/{wc['id']}", headers=other).status_code == 204
    assert c.get(BASE, headers=other).json()["data"] == []


def test_a_copy_the_person_can_no_longer_open_still_counts_towards_the_cap(env, monkeypatch):
    from app.instance_config import artifacts_limits
    from src.repositories import artifacts_repo

    c, owner, other = env["c"], env["owner"], env["other"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    assert c.post(BASE, json={"artifact_id": pub["id"]}, headers=other).status_code == 201
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {}, actor_id="analyst1")
    capped = {**artifacts_limits(), "max_working_copies_per_user": 1}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    refused = c.post(BASE, json={"title": "new"}, headers=other)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "working_copy_limit"


def test_demotion_to_reader_keeps_saving_but_not_publishing(env):
    from src.repositories import artifacts_repo

    c, owner, other = env["c"], env["owner"], env["other"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=other).json()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "read"}, actor_id="analyst1")
    saved = _save(env, wc, markdown="# Memo\n\nstill mine", who="other")
    assert saved.status_code == 200
    refused = _publish_as(env, saved.json(), "other")
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "insufficient_level"


def test_a_working_copy_belongs_to_its_owner_alone(env):
    wc = _new(env)
    c = env["c"]
    for call in (
        c.get(f"{BASE}/{wc['id']}", headers=env["other"]),
        _save(env, wc, markdown="# Stolen", who="other"),
        c.post(f"{BASE}/{wc['id']}/publish", json={"revision": wc["revision"]}, headers=env["other"]),
        c.post(f"{BASE}/{wc['id']}/preview-code", json={"revision": wc["revision"]}, headers=env["other"]),
        c.delete(f"{BASE}/{wc['id']}", headers=env["other"]),
    ):
        assert call.status_code == 404 and call.json()["detail"]["error"] == "working_copy_not_found"
    assert c.get(BASE, headers=env["other"]).json()["data"] == []
    assert [w["id"] for w in c.get(BASE, headers=env["owner"]).json()["data"]] == [wc["id"]]


def test_a_viewer_without_editor_level_cannot_open_the_source(env):
    c = env["c"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo", "instance_audience": "everyone"}, headers=env["owner"])
    opened = c.post(BASE, json={"artifact_id": pub.json()["id"]}, headers=env["other"])
    assert opened.status_code == 403 and opened.json()["detail"]["error"] == "insufficient_level"
    hidden = c.post("/api/artifacts", json={"markdown": "# Hidden"}, headers=env["owner"]).json()
    assert c.post(BASE, json={"artifact_id": hidden["id"]}, headers=env["other"]).status_code == 404


def test_a_restricted_principal_is_refused(env):
    c = env["c"]
    wc = _new(env)
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="agent-1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    c.app.dependency_overrides[get_current_user] = lambda: agent
    try:
        for call in (c.get(f"{BASE}/{wc['id']}"), c.get(BASE), c.post(BASE, json={})):
            assert call.status_code == 403 and call.json()["detail"]["error"] == "principal_not_supported"
    finally:
        c.app.dependency_overrides.pop(get_current_user, None)


def test_switch_off_closes_the_editor_but_the_owner_can_still_read_their_text(env, switch):
    wc = _new(env)
    switch["on"] = False
    c = env["c"]
    assert c.get(BASE, headers=env["owner"]).status_code == 200
    assert c.get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()["markdown"] == "# Plan\n\nfirst draft"
    for call in (
        c.post(BASE, json={}, headers=env["owner"]),
        c.delete(f"{BASE}/{wc['id']}", headers=env["owner"]),
        _save(env, wc, markdown="# x"),
        _publish(env, wc),
        c.post(f"{BASE}/{wc['id']}/preview-code", json={"revision": wc["revision"]}, headers=env["owner"]),
    ):
        assert call.status_code == 404 and call.json()["detail"]["error"] == "artifact_web_editor_disabled"


def test_slides_mode_must_match_the_front_matter_and_publish_starts_the_presentation(env):
    c, owner = env["c"], env["owner"]
    created = c.post(BASE, json={"title": "Deck", "mode": "slides"}, headers=owner).json()
    assert created["markdown"].startswith("---\nagnes:") and created["mode"] == "slides"
    derived = _save(env, created, markdown="# No front matter", mode="slides")
    assert derived.status_code == 200 and derived.json()["mode"] == "document"
    deck = _save(
        env,
        {**created, "revision": derived.json()["revision"]},
        markdown=created["markdown"] + "# One\n\n---\n\n# Two\n",
        mode="slides",
    ).json()
    published = _publish(env, deck).json()
    detail = c.get(f"/api/artifacts/{published['artifact_id']}", headers=owner).json()
    assert detail["presentation"] == "start"

    opened = c.post(BASE, json={"artifact_id": published["artifact_id"]}, headers=owner).json()
    assert opened["mode"] == "slides"
    back = _save(env, opened, markdown="# One\n\n---\n\n# Two\n", mode="document").json()
    assert _publish(env, back).status_code == 200
    detail = c.get(f"/api/artifacts/{published['artifact_id']}", headers=owner).json()
    assert detail["presentation"] == "available"


def test_oversize_markdown_is_refused(env, monkeypatch):
    from app.instance_config import artifacts_limits

    wc = _new(env)
    small = {**artifacts_limits(), "max_html_bytes": 100}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: small)
    too_big = _save(env, wc, markdown="x" * 200)
    assert too_big.status_code == 413 and too_big.json()["detail"]["error"] == "too_large"
    assert "max_html_bytes" in too_big.json()["detail"]["hint"]


def test_the_oversize_hint_names_the_working_copy_setting_when_it_is_the_smaller_cap(env, monkeypatch):
    from app.instance_config import artifacts_limits

    wc = _new(env)
    small = {**artifacts_limits(), "max_working_copy_bytes": 100}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: small)
    too_big = _save(env, wc, markdown="x" * 200)
    assert too_big.status_code == 413
    assert "max_working_copy_bytes" in too_big.json()["detail"]["hint"]


@pytest.fixture
def reader(env):
    return TestClient(env["c"].app, base_url=f"https://{HOST}")


def _mint(env, wc, who="owner"):
    r = env["c"].post(f"{BASE}/{wc['id']}/preview-code", json={"revision": wc["revision"]}, headers=env[who])
    return r


def _code_of(minted) -> str:
    return minted.json()["url"].split("c=", 1)[1]


def _code_path(env, wc) -> str:
    return f"/w/{wc['id']}/preview?c={_code_of(_mint(env, wc))}"


def _page_title(html: str) -> str:
    import re

    found = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
    assert found is not None
    return found.group(1).strip()


def test_a_page_without_a_heading_keeps_the_artifact_title_in_publish_and_preview(env, reader):
    from src.artifacts.service import service

    first = _publish(env, _new(env, markdown="## Plan\n\nno top heading", title="Quarterly plan")).json()
    opened = env["c"].post(BASE, json={"artifact_id": first["artifact_id"]}, headers=env["owner"]).json()
    saved = _save(env, opened, markdown="## Plan\n\nsecond version").json()
    page = reader.get(_code_path(env, saved))
    published = _publish(env, saved).json()
    html = service().read_html_text(first["artifact_id"], published["version"])
    assert _page_title(html) == "Quarterly plan"
    assert _page_title(page.text) == _page_title(html)


def test_preview_renders_exactly_the_saved_revision_with_the_embed_policy(env, reader):
    wc = _new(env, markdown="# Plan\n\nsaved words")
    minted = _mint(env, wc)
    assert minted.status_code == 200, minted.text
    url = minted.json()["url"]
    assert url.startswith(f"https://{HOST}/w/{wc['id']}/preview?c=")
    page = reader.get(url.removeprefix(f"https://{HOST}"))
    assert page.status_code == 200 and "saved words" in page.text
    csp = page.headers["content-security-policy"]
    assert "sandbox" in csp and "allow-same-origin" not in csp and f"frame-ancestors {MAIN}" in csp
    assert "connect-src 'none'" in csp
    assert "x-frame-options" not in page.headers and page.headers["cache-control"] == "private, no-store"
    assert "set-cookie" not in page.headers


def test_preview_code_is_single_use_and_bound_to_its_revision_and_working_copy(env, reader):
    wc = _new(env)
    code = _code_of(_mint(env, wc))
    path = f"/w/{wc['id']}/preview?c={code}"
    assert reader.get(path).status_code == 200
    assert reader.get(path).status_code == 404

    code = _code_of(_mint(env, wc))
    newer = _save(env, wc, markdown="# Plan\n\nchanged since").json()
    assert reader.get(f"/w/{wc['id']}/preview?c={code}").status_code == 404

    other = _new(env, markdown="# Other\n\nsecond document", title="Other")
    code = _code_of(_mint(env, newer))
    assert reader.get(f"/w/{other['id']}/preview?c={code}").status_code == 404
    assert reader.get(f"/w/{newer['id']}/preview?c={code}").status_code == 404


def test_preview_is_unreachable_without_a_code_on_the_main_origin_and_for_a_stale_mint(env, reader):
    wc = _new(env)
    assert reader.get(f"/w/{wc['id']}/preview").status_code == 404
    assert env["c"].get(f"/_pub/w/{wc['id']}/preview?c=x").status_code == 404
    stale = _mint(env, {**wc, "revision": wc["revision"] + 5})
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_revision"


def test_preview_equals_the_published_page_for_an_existing_artifact(env, reader):
    from src.artifacts.service import service

    first = _publish(env, _new(env)).json()
    opened = env["c"].post(BASE, json={"artifact_id": first["artifact_id"]}, headers=env["owner"]).json()
    header = "---\nagnes:\n  font:\n    heading: serif\n  width: wide\n---\n\n"
    saved = _save(env, opened, markdown=header + "# A different heading\n\nbody words").json()
    assert saved["title"] == "Plan"
    page = reader.get(_code_path(env, saved))
    assert page.status_code == 200
    published = _publish(env, saved).json()
    html = service().read_html_text(first["artifact_id"], published["version"])
    assert "<title>A different heading</title>" in html and "data:font/woff2;base64," in html
    assert page.text.startswith(html)


def test_an_illustration_saves_reopens_and_publishes_unchanged(env, reader):
    import json
    from pathlib import Path

    from src.artifacts import diagram_svg
    from src.artifacts.service import service

    cases = json.loads((Path(__file__).parents[1] / "fixtures" / "diagram_svg_cases.json").read_text(encoding="utf-8"))
    svg = next(entry["svg"] for entry in cases if entry["name"].startswith("an illustration with"))
    figure = diagram_svg.build_figure("Sunrise", svg)
    wc = _new(env, markdown=f"# Plan\n\n{figure}\n\nafter")
    reopened = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"])
    assert reopened.status_code == 200 and figure in reopened.json()["markdown"]
    page = reader.get(_code_path(env, wc))
    published = _publish(env, wc).json()
    html = service().read_html_text(published["artifact_id"], published["version"])
    assert figure in html and page.text.startswith(html)


def test_preview_redemption_rechecks_the_switch(env, reader, switch):
    wc = _new(env)
    code = _code_of(_mint(env, wc))
    switch["on"] = False
    assert reader.get(f"/w/{wc['id']}/preview?c={code}").status_code == 404
    switch["on"] = True


def test_publish_after_a_lost_receipt_and_more_autosaves_continues_the_same_artifact(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    first = _publish(env, wc).json()
    with artifact_working_copies_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET artifact_id = NULL, base_version = NULL, "
                "published_revision = NULL, published_version = NULL WHERE id = :id"
            ),
            {"id": wc["id"]},
        )
    later = _save(env, wc, markdown="# Plan\n\nwritten after the lost receipt").json()
    second = _publish(env, later)
    assert second.status_code == 200, second.text
    assert second.json()["artifact_id"] == first["artifact_id"] and second.json()["version"] == 2
    assert _version_count(first["artifact_id"]) == 2

    own_follow_up = _save(env, later, markdown="# Plan\n\nthird").json()
    assert _publish(env, own_follow_up).json()["version"] == 3


def test_publishing_under_a_pinned_head_leaves_the_presentation_setting_alone(env):
    c, owner = env["c"], env["owner"]
    created = c.post(BASE, json={"title": "Deck", "mode": "slides"}, headers=owner).json()
    deck = _save(env, created, markdown=created["markdown"] + "# One\n\n---\n\n# Two\n", mode="slides").json()
    artifact_id = _publish(env, deck).json()["artifact_id"]
    assert c.get(f"/api/artifacts/{artifact_id}", headers=owner).json()["presentation"] == "start"
    pinned = c.put(f"/api/artifacts/{artifact_id}/head", json={"mode": "pinned", "number": 1}, headers=owner)
    assert pinned.status_code == 200
    opened = c.post(BASE, json={"artifact_id": artifact_id}, headers=owner).json()
    flat = _save(env, opened, markdown="# One\n\n---\n\n# Two\n", mode="document").json()
    published = _publish(env, flat)
    assert published.status_code == 200 and published.json()["pinned"] is True
    assert c.get(f"/api/artifacts/{artifact_id}", headers=owner).json()["presentation"] == "start"


def test_listing_is_paginated_without_markdown_bodies(env):
    c, owner = env["c"], env["owner"]
    made = [_new(env, markdown=f"# Doc {n}\n\nbody {n}", title=f"Doc {n}") for n in range(3)]
    first = c.get(BASE, params={"limit": 2}, headers=owner).json()
    assert len(first["data"]) == 2 and first["has_more"] is True and first["next_cursor"]
    assert all("markdown" not in row and row["size_bytes"] > 0 for row in first["data"])
    rest = c.get(BASE, params={"limit": 2, "cursor": first["next_cursor"]}, headers=owner).json()
    assert rest["has_more"] is False and rest["next_cursor"] is None
    ids = [row["id"] for row in first["data"] + rest["data"]]
    assert sorted(ids) == sorted(w["id"] for w in made) and len(set(ids)) == 3
    bad = c.get(BASE, params={"cursor": "not-a-cursor"}, headers=owner)
    assert bad.status_code == 400
    assert c.get(f"{BASE}/{made[0]['id']}", headers=owner).json()["markdown"].startswith("# Doc 0")


def test_purging_the_artifact_keeps_the_working_copy_as_an_unpublished_document(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    saved = _save(env, wc, markdown="# Memo\n\nunpublished words").json()
    assert c.delete(f"/api/artifacts/{pub['id']}", headers=owner).status_code == 204
    assert c.delete(f"/api/artifacts/{pub['id']}/purge", headers=owner).status_code == 204

    kept = c.get(f"{BASE}/{wc['id']}", headers=owner)
    assert kept.status_code == 200
    assert kept.json()["artifact_id"] is None and kept.json()["markdown"] == "# Memo\n\nunpublished words"
    assert [w["id"] for w in c.get(BASE, headers=owner).json()["data"]] == [wc["id"]]
    again = _publish(env, saved if saved["revision"] == kept.json()["revision"] else kept.json())
    assert again.status_code == 200 and again.json()["artifact_id"] != pub["id"]


def _rebase(env, wc, to_version, who="owner", **extra):
    return env["c"].post(
        f"{BASE}/{wc['id']}/rebase",
        json={"to_version": to_version, "expected_revision": wc["revision"], **extra},
        headers=env[who],
    )


def _edited_behind(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1 text"}, headers=owner).json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    saved = _save(env, wc, markdown="# Memo\n\nmy edit").json()
    newer = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Memo\n\nv2 text", "base_version": 1}, headers=owner
    )
    assert newer.status_code == 201
    return pub, saved


def test_rebase_moves_the_copy_onto_the_newest_version_so_it_publishes_on_top(env):
    _pub, saved = _edited_behind(env)
    assert _publish(env, saved).status_code == 409
    moved = _rebase(env, saved, 2)
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["base_version"] == 2 and body["revision"] == saved["revision"] + 1 and "markdown" not in body
    kept = env["c"].get(f"{BASE}/{saved['id']}", headers=env["owner"]).json()
    assert kept["markdown"] == "# Memo\n\nmy edit"
    published = _publish(env, body)
    assert published.status_code == 200 and published.json()["version"] == 3


def test_rebase_can_replace_the_text_and_follows_the_front_matter_mode(env):
    _pub, saved = _edited_behind(env)
    deck = "---\nagnes:\n  mode: slides\n---\n\n# One\n\n---\n\n# Two\n"
    moved = _rebase(env, saved, 2, markdown=deck, title="Renamed")
    assert moved.status_code == 200, moved.text
    assert moved.json()["mode"] == "slides" and moved.json()["title"] == "Renamed"
    assert env["c"].get(f"{BASE}/{saved['id']}", headers=env["owner"]).json()["markdown"] == deck


def test_rebase_is_a_compare_and_set_on_the_revision_and_names_the_newest_version(env):
    _pub, saved = _edited_behind(env)
    stale = _rebase(env, {**saved, "revision": saved["revision"] + 5}, 2)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_revision"
    assert stale.json()["detail"]["current_revision"] == saved["revision"]
    wrong = _rebase(env, saved, 1)
    assert wrong.status_code == 409 and wrong.json()["detail"]["error"] == "base_not_head"
    assert wrong.json()["detail"]["head_version"] == 2
    assert env["c"].get(f"{BASE}/{saved['id']}", headers=env["owner"]).json()["revision"] == saved["revision"]


def test_rebase_is_owner_only_needs_editor_level_and_a_published_artifact(env):
    from src.repositories import artifacts_repo

    pub, saved = _edited_behind(env)
    hidden = _rebase(env, saved, 2, who="other")
    assert hidden.status_code == 404 and hidden.json()["detail"]["error"] == "working_copy_not_found"

    fresh = _new(env)
    unpublished = _rebase(env, fresh, 1)
    assert unpublished.status_code == 409 and unpublished.json()["detail"]["error"] == "invalid_state"

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    theirs = env["c"].post(BASE, json={"artifact_id": pub["id"]}, headers=env["other"]).json()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "read"}, actor_id="analyst1")
    demoted = _rebase(env, theirs, 2, who="other")
    assert demoted.status_code == 403 and demoted.json()["detail"]["error"] == "insufficient_level"


def test_rebase_is_closed_with_the_switch(env, switch):
    _pub, saved = _edited_behind(env)
    switch["on"] = False
    closed = _rebase(env, saved, 2)
    assert closed.status_code == 404 and closed.json()["detail"]["error"] == "artifact_web_editor_disabled"


def test_a_person_cannot_hold_more_working_copies_than_the_cap(env, monkeypatch):
    from app.instance_config import artifacts_limits

    capped = {**artifacts_limits(), "max_working_copies_per_user": 2}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    _new(env)
    _new(env)
    refused = env["c"].post(BASE, json={"title": "third"}, headers=env["owner"])
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "working_copy_limit"
    assert env["c"].post(BASE, json={"title": "theirs"}, headers=env["other"]).status_code == 201


def test_a_published_and_untouched_copy_does_not_count_towards_the_cap(env, monkeypatch):
    from app.instance_config import artifacts_limits

    capped = {**artifacts_limits(), "max_working_copies_per_user": 1}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    published = _new(env)
    assert _publish(env, published).status_code == 200
    assert env["c"].post(BASE, json={"title": "next"}, headers=env["owner"]).status_code == 201
    refused = env["c"].post(BASE, json={"title": "again"}, headers=env["owner"])
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "working_copy_limit"


def test_a_conditional_delete_keeps_a_copy_that_changed_or_was_published(env):
    c, owner = env["c"], env["owner"]
    fresh = c.post(BASE, json={"title": "fresh"}, headers=owner).json()
    saved = _save(env, fresh, markdown="# Edited").json()
    stale = c.delete(f"{BASE}/{fresh['id']}", params={"expected_revision": fresh["revision"]}, headers=owner)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_revision"
    assert c.get(f"{BASE}/{fresh['id']}", headers=owner).status_code == 200
    assert _publish(env, saved).status_code == 200
    kept = c.delete(f"{BASE}/{fresh['id']}", params={"expected_revision": saved["revision"]}, headers=owner)
    assert kept.status_code == 409
    untouched = c.post(BASE, json={"title": "untouched"}, headers=owner).json()
    gone = c.delete(f"{BASE}/{untouched['id']}", params={"expected_revision": untouched["revision"]}, headers=owner)
    assert gone.status_code == 204
    assert c.get(f"{BASE}/{untouched['id']}", headers=owner).status_code == 404


def test_a_working_copy_has_its_own_size_cap_and_the_body_is_refused_before_it_is_parsed(env, monkeypatch):
    from app.instance_config import artifacts_limits

    wc = _new(env)
    small = {**artifacts_limits(), "max_working_copy_bytes": 1024}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: small)
    over = _save(env, wc, markdown="x" * 2000)
    assert over.status_code == 413 and over.json()["detail"]["error"] == "too_large"
    flood = _save(env, wc, markdown="x" * 200_000)
    assert flood.status_code == 413
    assert flood.json()["detail"]["message"].startswith("request body is over")


def test_opening_the_artifact_after_a_lost_receipt_returns_the_same_copy_without_a_duplicate(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    first = _publish(env, wc).json()
    repo = artifact_working_copies_repo()
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET artifact_id = NULL, base_version = NULL, "
                "published_revision = NULL, published_version = NULL WHERE id = :id"
            ),
            {"id": wc["id"]},
        )
    opened = env["c"].post(BASE, json={"artifact_id": first["artifact_id"]}, headers=env["owner"])
    assert opened.status_code == 200, opened.text
    assert opened.json()["id"] == wc["id"] and opened.json()["base_version"] == 1
    assert len(env["c"].get(BASE, headers=env["owner"]).json()["data"]) == 1
    edited = _save(env, opened.json(), markdown="# Plan\n\nsecond").json()
    again = _publish(env, edited)
    assert again.status_code == 200 and again.json()["version"] == 2


def test_a_receipt_that_collides_with_a_linked_copy_is_dropped_instead_of_failing(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    first = _publish(env, wc).json()
    repo = artifact_working_copies_repo()
    twin = env["c"].post(BASE, json={"title": "twin"}, headers=env["owner"]).json()
    assert repo.record_publish(twin["id"], "analyst1", revision=1, version=1, artifact_id=first["artifact_id"]) is None
    assert repo.get(twin["id"])["artifact_id"] is None


def test_the_per_person_cap_holds_under_concurrent_creates(env, monkeypatch):
    from app.instance_config import artifacts_limits

    capped = {**artifacts_limits(), "max_working_copies_per_user": 3}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    codes: list[int] = []
    barrier = threading.Barrier(8)

    def attempt(n: int) -> None:
        barrier.wait()
        codes.append(env["c"].post(BASE, json={"title": f"t{n}"}, headers=env["owner"]).status_code)

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [201] * 3 + [409] * 5
    assert len(env["c"].get(BASE, headers=env["owner"]).json()["data"]) == 3


def test_replaying_a_publish_never_moves_the_base_back_after_a_rebase(env):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nv1"}, headers=owner).json()
    wc = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    saved = _save(env, wc, markdown="# Memo\n\nmine").json()
    assert _publish(env, saved).json()["version"] == 2
    newer = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Memo\n\nv3", "base_version": 2}, headers=owner
    )
    assert newer.status_code == 201
    assert _rebase(env, saved, 3).status_code == 200
    replay = _publish(env, saved)
    assert replay.status_code == 200 and replay.json()["version"] == 2
    assert c.get(f"{BASE}/{wc['id']}", headers=owner).json()["base_version"] == 3


def _shot(color=(30, 90, 200)) -> str:
    buffer = BytesIO()
    Image.new("RGB", (1200, 630), color).save(buffer, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _version_cover(artifact_id: str, number: int) -> tuple[str | None, str | None]:
    from src.repositories import artifacts_repo

    row = artifacts_repo().get_version(artifact_id, number)
    return row["cover_key"], row["cover_sha256"]


def _cover_source(env, artifact_id: str) -> str:
    return env["c"].get(f"/api/artifacts/{artifact_id}", headers=env["owner"]).json()["cover_source"]


def _sha(url: str) -> str:
    from src.artifacts import covers

    return covers.normalize_image(url).sha256


def test_a_snapshot_becomes_the_versions_own_cover(env, store):
    wc = _new(env)
    published = _publish(env, wc, snapshot_cover=_shot())
    assert published.status_code == 200, published.text
    artifact_id = published.json()["artifact_id"]
    key, digest = _version_cover(artifact_id, 1)
    assert key == f"artifacts/{artifact_id}/v1/cover.jpg" and key in store.objects
    assert digest == _sha(_shot())
    assert _cover_source(env, artifact_id) == "extracted"


@pytest.mark.parametrize(
    "bad",
    [
        "not a data url",
        "data:text/plain;base64,aGVsbG8=",
        "data:image/png;base64," + base64.b64encode(b"hello").decode(),
        "data:image/png;base64," + "A" * 3_000_000,
        12345,
        ["data:image/png;base64,AA"],
        {"url": "data:image/png;base64,AA"},
    ],
    ids=["text", "not-an-image-type", "undecodable", "oversized", "not-a-string", "list", "dict"],
)
def test_an_unusable_snapshot_never_fails_the_publish(env, store, bad):
    wc = _new(env)
    published = _publish(env, wc, snapshot_cover=bad)
    assert published.status_code == 200, published.text
    artifact_id = published.json()["artifact_id"]
    assert _version_cover(artifact_id, 1) == (None, None)
    assert not [k for k in store.objects if k.endswith(("cover.jpg", "cover.png"))]
    assert _cover_source(env, artifact_id) == "generated"


def test_a_valid_og_image_wins_over_the_snapshot(env):
    og = _shot((200, 40, 40))
    wc = _new(env, markdown=f'# Plan\n\n<meta property="og:image" content="{og}">\n')
    artifact_id = _publish(env, wc, snapshot_cover=_shot()).json()["artifact_id"]
    assert _version_cover(artifact_id, 1)[1] == _sha(og)


def test_a_malformed_og_image_falls_back_to_the_snapshot(env):
    wc = _new(env, markdown='# Plan\n\n<meta property="og:image" content="data:image/png;base64,!!!">\n')
    artifact_id = _publish(env, wc, snapshot_cover=_shot()).json()["artifact_id"]
    assert _version_cover(artifact_id, 1)[1] == _sha(_shot())


def test_a_retried_publish_of_the_same_revision_keeps_the_original_cover(env):
    wc = _new(env)
    first = _publish(env, wc, snapshot_cover=_shot()).json()
    key, digest = _version_cover(first["artifact_id"], 1)
    again = _publish(env, wc, snapshot_cover=_shot((10, 200, 10)))
    assert again.status_code == 200 and again.json()["version"] == 1
    assert _version_cover(first["artifact_id"], 1) == (key, digest)
    assert _version_count(first["artifact_id"]) == 1


def test_a_newer_version_without_a_snapshot_shows_the_generated_card_not_the_old_screenshot(env):
    wc = _new(env)
    artifact_id = _publish(env, wc, snapshot_cover=_shot()).json()["artifact_id"]
    assert _cover_source(env, artifact_id) == "extracted"
    later = _save(env, wc, markdown="# Plan\n\nsecond").json()
    assert _publish(env, later).json()["version"] == 2
    assert _version_cover(artifact_id, 2) == (None, None)
    assert _cover_source(env, artifact_id) == "generated"


def test_the_snapshot_is_ignored_while_the_editor_switch_is_off(env, switch, store):
    wc = _new(env)
    switch["on"] = False
    refused = _publish(env, wc, snapshot_cover=_shot())
    assert refused.status_code == 404
    assert not [k for k in store.objects if "/cover." in k]


def test_a_second_version_takes_its_own_snapshot(env):
    first = _publish(env, _new(env), snapshot_cover=_shot()).json()
    opened = env["c"].post(BASE, json={"artifact_id": first["artifact_id"]}, headers=env["owner"]).json()
    edited = _save(env, opened, markdown="# Plan\n\nsecond").json()
    other = _shot((10, 200, 10))
    published = _publish(env, edited, snapshot_cover=other)
    assert published.status_code == 200 and published.json()["version"] == 2
    assert _version_cover(first["artifact_id"], 2)[1] == _sha(other)
    assert _version_cover(first["artifact_id"], 1)[1] == _sha(_shot())


def test_an_unexpected_decoding_failure_never_fails_the_publish(env, monkeypatch):
    from src.artifacts import covers

    def _boom(*args, **kwargs):
        raise RuntimeError("decoder blew up")

    monkeypatch.setattr(covers, "normalize_image", _boom)
    published = _publish(env, _new(env), snapshot_cover=_shot())
    assert published.status_code == 200, published.text
    assert _version_cover(published.json()["artifact_id"], 1) == (None, None)


def _noise_png(side: int) -> str:
    import os

    buffer = BytesIO()
    Image.frombytes("RGB", (side, side), os.urandom(side * side * 3)).save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def test_the_publish_route_has_its_own_small_body_cap(env):
    from app.middleware.artifacts_body_limit import _body_cap

    wc = _new(env)
    cap = _body_cap(f"{BASE}/{wc['id']}/publish")
    assert cap < 5 * 1024 * 1024
    too_big = _publish(env, wc, snapshot_cover="A" * (cap + 1))
    assert too_big.status_code == 413

    large = _noise_png(320)
    assert 250_000 < len(large) < 600_000
    ok = _publish(env, wc, snapshot_cover=large)
    assert ok.status_code == 200, ok.text
    assert _version_cover(ok.json()["artifact_id"], 1)[0] is not None


def _chat_svc():
    from types import SimpleNamespace

    from src.repositories import artifact_working_copies_repo

    return SimpleNamespace(repo=artifact_working_copies_repo())


def _store_turn(wc, generation, n=1, owner="analyst1", **over):
    from src.artifacts import editor_assistant_chat as chat

    turn = chat.make_turn(
        turn_id=over.pop("turn_id", f"t{n}"),
        kind=over.pop("kind", "rewrite"),
        asked=over.pop("asked", f"ask {n}"),
        answered=over.pop("answered", f"answer {n}"),
        proposal=over.pop("proposal", f"proposal {n}"),
    )
    return chat.record_turn(_chat_svc(), owner, wc["id"], generation, turn) == chat.SAVED


def _chat_of(env, wc, who="owner"):
    return env["c"].get(f"{BASE}/{wc['id']}/assist/chat", headers=env[who])


def test_publishing_clears_the_saved_conversation_and_a_retry_of_that_revision_keeps_a_newer_one(env):
    wc = _new(env)
    assert _chat_of(env, wc).json() == {"generation": 0, "turns": []}
    assert _store_turn(wc, 0)
    assert [t["turn_id"] for t in _chat_of(env, wc).json()["turns"]] == ["t1"]

    assert _publish(env, wc).status_code == 200
    after = _chat_of(env, wc).json()
    assert after == {"generation": 1, "turns": []}

    assert _store_turn(wc, 1, n=2)
    retried = _publish(env, wc)
    assert retried.status_code == 200
    kept = _chat_of(env, wc).json()
    assert kept["generation"] == 1 and [t["turn_id"] for t in kept["turns"]] == ["t2"]

    later = _save(env, wc, markdown="# Plan\n\nsecond draft")
    assert later.status_code == 200
    assert _publish(env, later.json()).status_code == 200
    assert _chat_of(env, wc).json() == {"generation": 2, "turns": []}


def test_a_failed_publish_leaves_the_conversation_alone(env):
    wc = _new(env)
    assert _store_turn(wc, 0)
    _save(env, wc, markdown="# Plan\n\nnewer")
    stale = _publish(env, wc)
    assert stale.status_code == 409
    assert _chat_of(env, wc).json()["generation"] == 0
    assert len(_chat_of(env, wc).json()["turns"]) == 1


def test_a_publish_that_went_live_but_lost_its_receipt_clears_the_conversation_when_it_is_recorded(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    first = _publish(env, wc)
    assert first.status_code == 200
    with artifact_working_copies_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET artifact_id = NULL, base_version = NULL, "
                "published_revision = NULL, published_version = NULL WHERE id = :id"
            ),
            {"id": wc["id"]},
        )
    assert _store_turn(wc, 1)
    assert [t["turn_id"] for t in _chat_of(env, wc).json()["turns"]] == ["t1"]

    recovered = _publish(env, wc)
    assert recovered.status_code == 200
    assert _chat_of(env, wc).json() == {"generation": 2, "turns": []}


def test_two_concurrent_appends_both_survive(env):
    wc = _new(env)
    barrier = threading.Barrier(8)
    saved: list[bool] = []

    def append(n: int) -> None:
        barrier.wait()
        saved.append(_store_turn(wc, 0, n=n))

    threads = [threading.Thread(target=append, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(saved)
    assert sorted(t["turn_id"] for t in _chat_of(env, wc).json()["turns"]) == sorted(f"t{n}" for n in range(8))


def test_the_same_turn_id_is_saved_once(env):
    wc = _new(env)
    assert _store_turn(wc, 0, turn_id="same") and _store_turn(wc, 0, turn_id="same", answered="again")
    turns = _chat_of(env, wc).json()["turns"]
    assert [t["turn_id"] for t in turns] == ["same"] and turns[0]["answered"] == "answer 1"


def test_a_turn_for_an_old_generation_is_not_saved_and_a_discarded_copy_is_not_recreated(env):
    from src.repositories import artifact_working_copies_repo

    wc = _new(env)
    cleared = env["c"].delete(f"{BASE}/{wc['id']}/assist/chat", headers=env["owner"])
    assert cleared.status_code == 200 and cleared.json() == {"generation": 1}
    assert _store_turn(wc, 0) is False
    assert _chat_of(env, wc).json() == {"generation": 1, "turns": []}
    assert _store_turn(wc, None) is False

    assert env["c"].delete(f"{BASE}/{wc['id']}", headers=env["owner"]).status_code == 204
    assert _store_turn(wc, 1) is False
    assert artifact_working_copies_repo().get(wc["id"]) is None


def test_the_saved_conversation_is_bounded_by_turns_and_bytes(env):
    wc = _new(env)
    for n in range(60):
        assert _store_turn(wc, 0, n=n, proposal="x")
    turns = _chat_of(env, wc).json()["turns"]
    assert len(turns) == 50 and turns[0]["turn_id"] == "t10" and turns[-1]["turn_id"] == "t59"

    big = _new(env)
    for n in range(40):
        assert _store_turn(big, 0, n=n, proposal="é" * 8000)
    kept = _chat_of(env, big).json()["turns"]
    assert 1 <= len(kept) < 40 and kept[-1]["turn_id"] == "t39"
    assert len(json.dumps(kept, ensure_ascii=False).encode()) <= 200_000
    assert all(len(t["proposal"]) <= 8000 for t in kept)


def test_saving_the_document_does_not_touch_the_conversation_and_chat_writes_do_not_touch_the_revision(env):
    wc = _new(env)
    assert _store_turn(wc, 0)
    saved = _save(env, wc, markdown="# Plan\n\nedited")
    assert saved.status_code == 200
    assert len(_chat_of(env, wc).json()["turns"]) == 1
    before = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()
    assert _store_turn(wc, 0, n=2)
    env["c"].delete(f"{BASE}/{wc['id']}/assist/chat", headers=env["owner"])
    after = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()
    assert (after["revision"], after["updated_at"]) == (before["revision"], before["updated_at"])
    assert "assistant_chat" not in after


def test_nobody_else_and_no_agent_can_read_or_clear_a_conversation(env):
    wc = _new(env)
    assert _store_turn(wc, 0)
    for who in ("other",):
        assert _chat_of(env, wc, who).status_code == 404
        assert env["c"].delete(f"{BASE}/{wc['id']}/assist/chat", headers=env[who]).status_code == 404
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="agent-1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    env["c"].app.dependency_overrides[get_current_user] = lambda: agent
    try:
        assert _chat_of(env, wc).status_code == 403
        assert env["c"].delete(f"{BASE}/{wc['id']}/assist/chat", headers=env["owner"]).status_code == 403
    finally:
        env["c"].app.dependency_overrides.pop(get_current_user, None)
    assert [t["turn_id"] for t in _chat_of(env, wc).json()["turns"]] == ["t1"]


def test_the_chat_routes_answer_like_their_siblings_when_the_switch_is_off(env, switch):
    wc = _new(env)
    assert _store_turn(wc, 0)
    switch["on"] = False
    read = _chat_of(env, wc)
    cleared = env["c"].delete(f"{BASE}/{wc['id']}/assist/chat", headers=env["owner"])
    for answer in (read, cleared):
        assert answer.status_code == 404 and answer.json()["detail"]["error"] == "artifact_web_editor_disabled"
    switch["on"] = True
    assert len(_chat_of(env, wc).json()["turns"]) == 1


@pytest.fixture
def pages_switch(monkeypatch, switch):
    from app import switches

    real = switches.switch_value
    state = {"knowledge": True, "reader": False}

    def fake(name):
        if name == "artifact_knowledge_spaces":
            return state["knowledge"]
        if name == "artifact_space_reader":
            return state["reader"]
        return real(name)

    monkeypatch.setattr(switches, "switch_value", fake)
    return state


def _home_and_page(env, markdown="# Details\n\nfirst page text", title="Details"):
    c, owner = env["c"], env["owner"]
    pub = c.post("/api/artifacts", json={"markdown": "# Memo\n\nhome text"}, headers=owner).json()
    page = c.post(f"/api/artifacts/{pub['id']}/pages", json={"title": title, "markdown": markdown}, headers=owner)
    assert page.status_code == 201, page.text
    return pub, page.json()


def _open_page(env, pub, page, who="owner"):
    return env["c"].post(BASE, json={"artifact_id": pub["id"], "page_id": page["id"]}, headers=env[who])


def _page_draft(env, pub, page, markdown=None):
    wc = _open_page(env, pub, page).json()
    if markdown is None:
        return wc
    saved = _save(env, wc, markdown=markdown)
    assert saved.status_code == 200, saved.text
    return saved.json()


def _page_versions(page_id: str) -> list[int]:
    from src.repositories import artifact_pages_repo

    return sorted(int(v["number"]) for v in artifact_pages_repo().versions(page_id))


def test_a_page_draft_is_separate_from_the_home_draft_and_every_lookup_names_its_target(env, pages_switch):
    from src.artifacts.working_copies import working_copies
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    opened = _open_page(env, pub, page)
    assert opened.status_code == 201, opened.text
    wc = opened.json()
    assert wc["page_id"] == page["id"] and wc["artifact_id"] == pub["id"]
    assert wc["markdown"].startswith("# Details") and wc["base_version"] == 1
    assert wc["pinned"] is False and wc["title"] == "Details"

    home = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner)
    assert home.status_code == 201 and home.json()["id"] != wc["id"]
    assert home.json()["page_id"] is None and "home text" in home.json()["markdown"]
    assert (
        c.post(BASE, json={"artifact_id": pub["id"], "page_id": "home"}, headers=owner).json()["id"]
        == home.json()["id"]
    )
    again = _open_page(env, pub, page)
    assert again.status_code == 200 and again.json()["id"] == wc["id"]

    repo = artifact_working_copies_repo()
    assert repo.get_for_artifact(pub["id"], "analyst1", None)["id"] == home.json()["id"]
    assert repo.get_for_artifact(pub["id"], "analyst1", page["id"])["id"] == wc["id"]

    listed = {w["id"]: w for w in c.get(BASE, headers=owner).json()["data"]}
    assert listed[wc["id"]]["page_id"] == page["id"] and listed[wc["id"]]["artifact_title"] == "Memo"
    assert listed[home.json()["id"]]["page_id"] is None
    saved = _save(env, wc, markdown="# Details\n\nsecond")
    assert saved.json()["page_id"] == page["id"]
    assert c.get(f"{BASE}/{wc['id']}", headers=owner).json()["page_id"] == page["id"]

    artifacts_repo()
    svc = working_copies()
    artifact = artifacts_repo().get(pub["id"])
    html = _save(
        env, {**wc, "revision": saved.json()["revision"]}, markdown="# Details\n\nwith a note.[^1]\n\n[^1]: the note"
    )
    assert html.status_code == 200
    c.delete(f"{BASE}/{home.json()['id']}", headers=owner)
    assert svc.edit_route("analyst1", artifact)[0] == "editor"
    assert svc.edit_route("analyst1", artifact, page["id"])[0] == "agnes"


def test_opening_a_page_draft_refuses_what_is_not_a_page_of_this_artifact_or_not_markdown(env, pages_switch):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=owner).json()
    foreign = c.post(BASE, json={"artifact_id": other["id"], "page_id": page["id"]}, headers=owner)
    assert foreign.status_code == 404 and foreign.json()["detail"]["error"] == "not_found"
    missing = c.post(BASE, json={"artifact_id": pub["id"], "page_id": "ap_missing"}, headers=owner)
    assert missing.status_code == 404
    bare = c.post(BASE, json={"page_id": page["id"]}, headers=owner)
    assert bare.status_code == 400 and bare.json()["detail"]["error"] == "invalid_content"
    empty = c.post(BASE, json={"artifact_id": pub["id"], "page_id": ""}, headers=owner)
    assert empty.status_code == 400 and empty.json()["detail"]["error"] == "invalid_content"
    assert c.get(BASE, headers=owner).json()["data"] == []

    pages_switch["reader"] = True
    html = c.post(
        f"/api/artifacts/{pub['id']}/pages",
        json={"title": "Dash", "html": "<html><body>x</body></html>", "markdown_source": "# Dash\n\nx"},
        headers=owner,
    )
    assert html.status_code == 201, html.text
    refused = _open_page(env, pub, html.json())
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "source_not_markdown"
    assert (
        refused.json()["detail"]["artifact_id"] == pub["id"]
        and refused.json()["detail"]["page_id"] == html.json()["id"]
    )


def test_a_forged_draft_pointing_at_another_artifacts_page_cannot_save_or_adopt_receipts(env, pages_switch):
    from src.repositories import artifact_pages_repo, artifact_working_copies_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=owner).json()
    wc = _page_draft(env, pub, page, markdown="# Details\n\nmine")
    with artifact_working_copies_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_working_copies SET artifact_id = :a WHERE id = :id"),
            {"a": other["id"], "id": wc["id"]},
        )
        conn.execute(
            sa.text("UPDATE artifact_page_versions SET publish_token = :t WHERE page_id = :p AND number = 1"),
            {"t": f"wc:{wc['id']}:{wc['revision']}", "p": page["id"]},
        )
    assert _save(env, wc, markdown="# x").status_code == 404
    refused = _publish(env, wc)
    assert refused.status_code == 404 and refused.json()["detail"]["error"] == "not_found"
    row = artifact_working_copies_repo().get(wc["id"])
    assert row["published_revision"] is None and row["published_version"] is None
    assert _page_versions(page["id"]) == [1]
    assert artifact_pages_repo().get(pub["id"], page["id"])["head_version"] == 1


def test_a_lost_page_publish_response_is_retried_into_the_same_page_receipt(env, pages_switch):
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nsecond text")
    first = _publish(env, wc)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["artifact_id"] == pub["id"] and body["page_id"] == page["id"]
    assert body["version"] == 2 and body["head_version"] == 2 and body["pinned"] is False
    assert body["url"] is None and body["share_id"] == pub["share_id"]
    assert artifacts_repo().get(pub["id"])["head_version"] == 1

    with artifact_working_copies_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET base_version = 1, published_revision = NULL, "
                "published_version = NULL WHERE id = :id"
            ),
            {"id": wc["id"]},
        )
    retry = _publish(env, wc)
    assert retry.status_code == 200, retry.text
    assert retry.json() == body
    assert _page_versions(page["id"]) == [1, 2]
    receipt = c.get(f"{BASE}/{wc['id']}", headers=owner).json()
    assert receipt["published_version"] == 2 and receipt["base_version"] == 2 and receipt["page_id"] == page["id"]

    pages_switch["reader"] = True
    moved = _save(env, receipt, markdown="# Details\n\nthird text").json()
    with_url = _publish(env, moved).json()
    assert with_url["url"].endswith(f"/pages/{page['id']}") and with_url["version"] == 3


def test_a_page_whose_header_names_a_design_system_publishes_the_way_it_previews(env, pages_switch):
    c, owner = env["c"], env["owner"]
    bundle = {"tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}}, "roles": {}, "guidance": "# G"}
    ds = c.post("/api/design-systems", json={"slug": "house", "name": "House"}, headers=owner).json()
    assert c.post("/api/design-systems/house/versions", json={"bundle": bundle}, headers=owner).status_code == 201
    header = f"---\nagnes:\n  design_system: {ds['id']}@1\n---\n\n"
    pub, page = _home_and_page(env)

    styled = c.post(
        f"/api/artifacts/{pub['id']}/pages", json={"title": "Styled", "markdown": header + "# Styled\n"}, headers=owner
    )
    assert styled.status_code == 201, styled.text
    via_api = c.post(
        f"/api/artifacts/{pub['id']}/pages/{page['id']}/versions",
        json={"markdown": header + "# Details\n\nstyled", "base_version": 1},
        headers=owner,
    )
    assert via_api.status_code == 201, via_api.text
    wc = _page_draft(env, pub, page, markdown=header + "# Details\n\nstyled again")
    published = _publish(env, wc)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 3


def test_turning_pages_off_mid_session_freezes_operations_but_keeps_the_draft_readable(env, pages_switch, reader):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nmy words")
    spare = _page_draft(env, pub, page)
    code_path = _code_path(env, wc)

    pages_switch["knowledge"] = False
    assert c.get(f"{BASE}/{wc['id']}", headers=owner).json()["markdown"] == "# Details\n\nmy words"
    assert [w["id"] for w in c.get(BASE, headers=owner).json()["data"]] == [wc["id"]]
    calls = (
        _save(env, wc, markdown="# x"),
        _publish(env, wc),
        _rebase(env, wc, 1),
        _mint(env, wc),
        _open_page(env, pub, page),
    )
    for call in calls:
        assert call.status_code == 404, call.text
        assert call.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    assert reader.get(code_path).status_code == 404
    assert c.get(f"{BASE}/{wc['id']}", headers=owner).json()["revision"] == wc["revision"]

    pages_switch["knowledge"] = True
    resumed = _save(env, wc, markdown="# Details\n\nback again")
    assert resumed.status_code == 200 and resumed.json()["page_id"] == page["id"]
    pages_switch["knowledge"] = False
    assert c.delete(f"{BASE}/{spare['id']}", headers=owner).status_code == 204


def test_turning_pages_off_during_an_in_flight_page_publish_cancels_it_and_keeps_the_draft(
    env, pages_switch, store, monkeypatch
):
    from src.repositories import artifact_pages_repo

    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nlate words")
    real_put = store.put_bytes

    def flip(*args, **kwargs):
        pages_switch["knowledge"] = False
        return real_put(*args, **kwargs)

    monkeypatch.setattr(store, "put_bytes", flip)
    cancelled = _publish(env, wc)
    assert cancelled.status_code == 404
    assert cancelled.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    monkeypatch.setattr(store, "put_bytes", real_put)
    assert _page_versions(page["id"]) == [1]
    assert artifact_pages_repo().has_reserved(page["id"]) is False
    kept = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"])
    assert kept.status_code == 200 and kept.json()["published_revision"] is None

    pages_switch["knowledge"] = True
    again = _publish(env, wc)
    assert again.status_code == 200 and again.json()["version"] == 3
    assert _page_versions(page["id"]) == [1, 3]


def test_losing_access_hides_a_page_draft_and_its_titles(env, pages_switch):
    from src.repositories import artifacts_repo

    c = env["c"]
    pub, page = _home_and_page(env)
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "read"}, actor_id="analyst1")
    reader_level = _open_page(env, pub, page, who="other")
    assert reader_level.status_code == 403 and reader_level.json()["detail"]["error"] == "insufficient_level"
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    wc = _open_page(env, pub, page, who="other").json()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {}, actor_id="analyst1")
    assert c.get(f"{BASE}/{wc['id']}", headers=env["other"]).status_code == 404
    assert _save(env, wc, markdown="# x", who="other").status_code == 404
    assert _publish_as(env, wc, "other").status_code == 404
    listed = c.get(BASE, headers=env["other"]).json()["data"]
    assert len(listed) == 1 and listed[0]["access_lost"] is True
    assert listed[0]["title"] == "" and listed[0]["page_id"] is None and listed[0]["artifact_title"] is None
    assert c.delete(f"{BASE}/{wc['id']}", headers=env["other"]).status_code == 204


def test_a_trashed_then_restored_page_resumes_the_same_draft(env, pages_switch):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nwhile it lived")
    assert c.delete(f"/api/artifacts/{pub['id']}/pages/{page['id']}", headers=owner).status_code == 204

    assert c.get(f"{BASE}/{wc['id']}", headers=owner).json()["markdown"] == "# Details\n\nwhile it lived"
    for call in (_save(env, wc, markdown="# x"), _publish(env, wc), _mint(env, wc), _open_page(env, pub, page)):
        assert call.status_code == 409 and call.json()["detail"]["error"] == "invalid_state", call.text
    assert _rebase(env, wc, 1).status_code == 409

    assert c.post(f"/api/artifacts/{pub['id']}/pages/{page['id']}/restore", headers=owner).status_code == 204
    resumed = _save(env, wc, markdown="# Details\n\nafter the bin")
    assert resumed.status_code == 200 and resumed.json()["id"] == wc["id"]
    assert _open_page(env, pub, page).json()["id"] == wc["id"]
    assert _publish(env, resumed.json()).status_code == 200


def test_concurrent_opens_of_one_page_draft_make_exactly_one_draft(env, pages_switch):
    from src.repositories import artifact_working_copies_repo

    pub, page = _home_and_page(env)
    statuses: list[int] = []
    ids: list[str] = []
    barrier = threading.Barrier(4)

    def attempt() -> None:
        barrier.wait()
        r = _open_page(env, pub, page)
        statuses.append(r.status_code)
        ids.append(r.json()["id"])

    threads = [threading.Thread(target=attempt) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(statuses) == [200, 200, 200, 201]
    assert len(set(ids)) == 1
    with artifact_working_copies_repo().engine.connect() as conn:
        count = conn.execute(
            sa.text("SELECT count(*) FROM artifact_working_copies WHERE page_id = :p"), {"p": page["id"]}
        ).scalar()
    assert count == 1


def test_purging_a_page_or_its_artifact_drops_the_page_drafts_and_leaves_the_home_draft(env, pages_switch):
    from src.repositories import artifact_pages_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    page_draft = _page_draft(env, pub, page)
    home_draft = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()
    with artifact_pages_repo().engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_pages WHERE id = :p"), {"p": page["id"]})
    assert c.get(f"{BASE}/{page_draft['id']}", headers=owner).status_code == 404
    assert c.get(f"{BASE}/{home_draft['id']}", headers=owner).status_code == 200

    pub2, page2 = _home_and_page(env, title="Second")
    kept = _page_draft(env, pub2, page2)
    assert c.delete(f"/api/artifacts/{pub2['id']}", headers=owner).status_code == 204
    assert c.delete(f"/api/artifacts/{pub2['id']}/purge", headers=owner).status_code == 204
    assert c.get(f"{BASE}/{kept['id']}", headers=owner).status_code == 404


def test_a_subpage_can_be_slides_and_publishing_it_leaves_the_presentation_setting_alone(env, pages_switch):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    before = c.get(f"/api/artifacts/{pub['id']}", headers=owner).json()["presentation"]
    deck = "---\nagnes:\n  mode: slides\n---\n\n# One\n\n---\n\n# Two\n"
    wc = _page_draft(env, pub, page, markdown=deck)
    assert wc["mode"] == "slides"
    published = _publish(env, wc)
    assert published.status_code == 200, published.text
    after = c.get(f"/api/artifacts/{pub['id']}", headers=owner).json()
    assert after["presentation"] == before and after["head_version"] == 1


def test_a_reserved_page_version_means_publish_in_progress_and_an_aborted_one_never_blocks(env, pages_switch):
    from src.repositories import artifact_pages_repo

    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nsecond")
    repo = artifact_pages_repo()
    with repo.engine.begin() as conn:
        repo.reserve(
            conn,
            page_id=page["id"],
            number=2,
            title="Details",
            note=None,
            base_version=1,
            author_user_id="other1",
            author_agent_id=None,
            html_key="k/index.html",
            source_key="k/source.md",
            publish_token=None,
        )
    blocked = _publish(env, wc)
    assert blocked.status_code == 409 and blocked.json()["detail"]["error"] == "publish_in_progress"
    rebase = _rebase(env, wc, 1)
    assert rebase.status_code == 409 and rebase.json()["detail"]["error"] == "publish_in_progress"

    with repo.engine.begin() as conn:
        repo.abort(conn, page["id"], 2)
    assert repo.get(pub["id"], page["id"])["latest_version"] == 2
    published = _publish(env, wc)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 3 and _page_versions(page["id"]) == [1, 3]


def test_a_page_draft_rebases_onto_the_newest_page_version_and_publishes_on_top(env, pages_switch):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nmy edit")
    newer = c.post(
        f"/api/artifacts/{pub['id']}/pages/{page['id']}/versions",
        json={"markdown": "# Details\n\ntheir edit", "base_version": 1},
        headers=owner,
    )
    assert newer.status_code == 201, newer.text
    behind = _publish(env, wc)
    assert behind.status_code == 409 and behind.json()["detail"]["error"] == "base_not_head"
    assert behind.json()["detail"]["head_version"] == 2
    wrong = _rebase(env, wc, 1)
    assert wrong.status_code == 409 and wrong.json()["detail"]["head_version"] == 2
    moved = _rebase(env, wc, 2)
    assert moved.status_code == 200 and moved.json()["base_version"] == 2 and moved.json()["page_id"] == page["id"]
    published = _publish(env, moved.json())
    assert published.status_code == 200 and published.json()["version"] == 3
    assert published.json()["head_version"] == 3


def test_publish_and_preview_share_one_page_title_rule(env, pages_switch, reader, store):
    from src.repositories import artifact_pages_repo

    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="## Section\n\nno top heading")
    preview = reader.get(_code_path(env, wc))
    published = _publish(env, wc).json()
    version = artifact_pages_repo().version(page["id"], published["version"])
    html = store.get_bytes(version["html_key"]).decode("utf-8")
    assert version["title"] == "Details"
    assert _page_title(html) == "Details" == _page_title(preview.text)

    current = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()
    headed = _save(env, current, markdown="# Renamed page\n\ntext", title="Old draft title").json()
    preview = reader.get(_code_path(env, headed))
    published = _publish(env, headed).json()
    version = artifact_pages_repo().version(page["id"], published["version"])
    assert version["title"] == "Renamed page" == _page_title(preview.text)

    current = env["c"].get(f"{BASE}/{wc['id']}", headers=env["owner"]).json()
    long_heading = _save(env, current, markdown="# " + "x" * 501 + "\n\ntext", title="Notes").json()
    published = _publish(env, long_heading)
    assert published.status_code == 200
    assert artifact_pages_repo().version(page["id"], published.json()["version"])["title"] == "Notes"


def test_publishing_a_page_stores_summary_and_keywords_and_inherits_what_is_omitted(env, pages_switch):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import artifact_pages_repo

    pub, page = _home_and_page(env)
    first = _publish(env, _page_draft(env, pub, page, markdown="# Details\n\nx"), summary="Base", keywords=["k"])
    assert first.status_code == 200, first.text
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_page_versions SET summary_source = 'llm' WHERE page_id = :p AND number = 2"),
            {"p": page["id"]},
        )
    rows = {v["number"]: v for v in artifact_pages_repo().versions(page["id"])}
    assert rows[2]["summary"] == "Base" and rows[2]["keywords"] == ["k"]

    inherited = _publish(env, _page_draft(env, pub, page, markdown="# Details\n\ny"))
    assert inherited.status_code == 200, inherited.text
    third = artifact_pages_repo().version(page["id"], 3)
    assert (third["summary"], third["summary_source"], third["keywords"]) == ("Base", "llm", ["k"])

    cleared = _publish(env, _page_draft(env, pub, page, markdown="# Details\n\nz"), summary="")
    assert cleared.status_code == 200, cleared.text
    fourth = artifact_pages_repo().version(page["id"], 4)
    assert (fourth["summary"], fourth["summary_source"], fourth["keywords"]) == (None, None, ["k"])

    edited = _publish(env, _page_draft(env, pub, page, markdown="# Details\n\nw"), summary="Mine", keywords=[])
    assert edited.status_code == 200, edited.text
    fifth = artifact_pages_repo().version(page["id"], 5)
    assert (fifth["summary"], fifth["summary_source"], fifth["keywords"]) == ("Mine", "author", [])


def test_space_members_say_whether_the_viewer_can_edit_them(env, pages_switch):
    from src.repositories import artifacts_repo

    c, owner = env["c"], env["owner"]
    made = {
        name: c.post("/api/artifacts", json={"markdown": f"# {name}"}, headers=owner).json()
        for name in ("Hub", "Editable", "ReadOnly", "Hidden")
    }
    assert c.put(f"/api/artifacts/{made['Hub']['id']}/space", json={"enabled": True}, headers=owner).status_code == 204
    for name in ("Editable", "ReadOnly", "Hidden"):
        r = c.put(f"/api/artifacts/{made['Hub']['id']}/space-members/{made[name]['id']}", json={}, headers=owner)
        assert r.status_code == 204, r.text
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, made["Hub"]["id"], {"other1": "read"}, actor_id="analyst1")
        repo.replace_user_grants(conn, made["Editable"]["id"], {"other1": "manage"}, actor_id="analyst1")
        repo.replace_user_grants(conn, made["ReadOnly"]["id"], {"other1": "read"}, actor_id="analyst1")

    url = f"/api/artifacts/{made['Hub']['id']}/space-members"
    theirs = c.get(url, headers=env["other"]).json()
    items = {item["id"]: item for item in theirs["data"]}
    assert set(items) == {made["Editable"]["id"], made["ReadOnly"]["id"]} and theirs["partial"] is True
    assert items[made["Editable"]["id"]]["can_edit"] is True
    assert items[made["ReadOnly"]["id"]]["can_edit"] is False
    mine = c.get(url, headers=owner).json()
    assert len(mine["data"]) == 3 and all(item["can_edit"] for item in mine["data"]) and mine["partial"] is False
    inverse = c.get(f"/api/artifacts/{made['Editable']['id']}/spaces", headers=env["other"]).json()
    assert [item["id"] for item in inverse["data"]] == [made["Hub"]["id"]]


def test_a_page_publish_takes_the_quota_counter_before_the_artifact_row_like_a_home_publish(env, pages_switch):
    from src.artifacts.service import _utc_day, service
    from src.repositories import artifacts_repo

    pub, page = _home_and_page(env)
    repo = artifacts_repo()
    key = f"{pub['id']}:{service()._actor_key({'id': 'analyst1', 'agent_id': None})}"
    result: dict = {}

    def publish() -> None:
        result["r"] = env["c"].post(
            f"/api/artifacts/{pub['id']}/pages/{page['id']}/versions",
            json={"markdown": "# Details\n\nnext", "base_version": 1},
            headers=env["owner"],
        )

    with repo.engine.connect() as conn, conn.begin():
        repo.bump_counter(conn, "versions", key, _utc_day())
        holder = _backend_pid(conn)
        worker = threading.Thread(target=publish)
        worker.start()
        wait_until(lambda: _a_backend_waits_on(repo.engine, holder), timeout=30)
        assert repo.get_in(conn, pub["id"], for_update=True) is not None
    worker.join(30)
    assert result["r"].status_code == 201, result["r"].text


def test_a_retried_page_publish_does_not_spend_the_daily_quota_again(env, pages_switch):
    from src.artifacts.service import _utc_day, service
    from src.repositories import artifacts_repo

    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nsecond")
    key = f"{pub['id']}:{service()._actor_key({'id': 'analyst1', 'agent_id': None})}"
    assert _publish(env, wc).status_code == 200
    spent = artifacts_repo().read_counter("versions", key, _utc_day())
    with artifact_working_copies_repo_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_working_copies SET published_revision = NULL, published_version = NULL WHERE id = :i"
            ),
            {"i": wc["id"]},
        )
    assert _publish(env, wc).status_code == 200
    assert artifacts_repo().read_counter("versions", key, _utc_day()) == spent


def _backend_pid(conn) -> int:
    return conn.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()


def _a_backend_waits_on(engine, holder_pid: int) -> bool:
    with engine.connect() as probe:
        return bool(
            probe.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND CAST(:holder AS integer) = ANY(pg_blocking_pids(pid))"
                ),
                {"holder": holder_pid},
            ).scalar_one()
        )


def artifact_working_copies_repo_engine():
    from src.repositories import artifact_working_copies_repo

    return artifact_working_copies_repo().engine


@pytest.mark.parametrize("operation", ["save", "rebase"])
@pytest.mark.parametrize("change", ["trash", "switch_off"])
def test_a_save_or_rebase_revalidates_the_page_under_lock_when_it_changes_after_the_check(
    env, pages_switch, operation, change
):
    from src.repositories import artifact_pages_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nkept")
    result: dict = {}

    def attempt() -> None:
        if operation == "save":
            result["r"] = _save(env, wc, markdown="# Details\n\nlost")
        else:
            result["r"] = _rebase(env, wc, 1, markdown="# Details\n\nlost")

    repo = artifact_pages_repo()
    with repo.engine.connect() as conn, conn.begin():
        conn.execute(sa.text("SELECT 1 FROM artifact_pages WHERE id = :p FOR UPDATE"), {"p": page["id"]})
        holder = _backend_pid(conn)
        worker = threading.Thread(target=attempt)
        worker.start()
        wait_until(lambda: _a_backend_waits_on(repo.engine, holder), timeout=30)
        assert worker.is_alive()
        if change == "trash":
            conn.execute(sa.text("UPDATE artifact_pages SET trashed_at = now() WHERE id = :p"), {"p": page["id"]})
        else:
            pages_switch["knowledge"] = False
    worker.join(30)
    refused = result["r"]
    expected = "invalid_state" if change == "trash" else "artifact_knowledge_spaces_disabled"
    assert refused.status_code in (404, 409) and refused.json()["detail"]["error"] == expected, refused.text
    pages_switch["knowledge"] = True
    kept = c.get(f"{BASE}/{wc['id']}", headers=owner).json()
    assert kept["markdown"] == "# Details\n\nkept" and kept["revision"] == wc["revision"]


def test_the_page_switch_is_rechecked_under_the_locks_of_the_page_finalize(env, pages_switch, store, monkeypatch):
    from src.repositories import artifacts_repo

    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nlate")
    repo = artifacts_repo()
    real_put = store.put_bytes
    held: dict = {}

    def hook(*args, **kwargs):
        out = real_put(*args, **kwargs)
        if not held:
            conn = repo.engine.connect()
            trans = conn.begin()
            repo.get_in(conn, pub["id"], for_update=True)
            held["conn"] = conn
            holder = _backend_pid(conn)

            def release() -> None:
                try:
                    wait_until(lambda: _a_backend_waits_on(repo.engine, holder), timeout=30)
                    pages_switch["knowledge"] = False
                finally:
                    trans.commit()
                    conn.close()

            threading.Thread(target=release).start()
        return out

    monkeypatch.setattr(store, "put_bytes", hook)
    refused = _publish(env, wc)
    monkeypatch.setattr(store, "put_bytes", real_put)
    assert refused.status_code == 404
    assert refused.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    assert _page_versions(page["id"]) == [1]


def test_a_page_the_editor_cannot_keep_intact_returns_the_agnes_handoff_instead_of_opening(env, pages_switch):
    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env, markdown="# Details\n\nCopyright &copy; 2026")
    refused = _open_page(env, pub, page)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "source_not_markdown"
    detail = refused.json()["detail"]
    assert detail["artifact_id"] == pub["id"] and detail["page_id"] == page["id"] and detail["reason"] == "entity"
    assert c.get(BASE, headers=owner).json()["data"] == []


@pytest.mark.parametrize("chat_on", [True, False])
def test_the_agnes_handoff_for_a_page_names_the_page_in_both_routes(env, pages_switch, monkeypatch, chat_on):
    from urllib.parse import unquote

    from app.artifacts.edit_entry import edit_entry
    from src.repositories import artifacts_repo

    pub, page = _home_and_page(env)
    _page_draft(env, pub, page, markdown="# Details\n\nwith a note.[^1]\n\n[^1]: the note")
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: chat_on)
    artifact = {**artifacts_repo().get(pub["id"]), "chat_enabled": True}
    entry = edit_entry(None, {"id": "analyst1"}, artifact, "manage", {"id": page["id"], "title": "Details"})
    assert entry is not None and entry.route == "agnes"
    url = unquote(entry.agnes_url)
    assert page["id"] in url and "Details" in url
    assert url.startswith(f"/artifacts/{pub['share_id']}/ask?" if chat_on else "/chat?q=")


def test_the_edit_route_of_an_existing_page_draft_follows_the_pages_switch_and_the_bin(env, pages_switch):
    from src.artifacts.working_copies import working_copies
    from src.repositories import artifacts_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    _page_draft(env, pub, page, markdown="# Details\n\nfine")
    artifacts_repo()
    svc = working_copies()
    artifact = artifacts_repo().get(pub["id"])
    assert svc.edit_route("analyst1", artifact, page["id"])[0] == "editor"
    pages_switch["knowledge"] = False
    assert svc.edit_route("analyst1", artifact, page["id"])[0] == "none"
    pages_switch["knowledge"] = True
    assert c.delete(f"/api/artifacts/{pub['id']}/pages/{page['id']}", headers=owner).status_code == 204
    assert svc.edit_route("analyst1", artifact, page["id"])[0] == "none"


def test_the_single_draft_response_says_why_it_is_blocked_without_changing_anything(env, pages_switch):
    from src.repositories import artifacts_repo

    c, owner = env["c"], env["owner"]
    pub, page = _home_and_page(env)
    wc = _page_draft(env, pub, page, markdown="# Details\n\nwords")
    home = c.post(BASE, json={"artifact_id": pub["id"]}, headers=owner).json()

    def blocked(draft):
        r = c.get(f"{BASE}/{draft['id']}", headers=owner)
        assert r.status_code == 200, r.text
        return r.json()["blocked"]

    assert blocked(wc) is None and blocked(home) is None
    pages_switch["knowledge"] = False
    assert blocked(wc)["code"] == "artifact_knowledge_spaces_disabled" and blocked(home) is None
    pages_switch["knowledge"] = True
    assert c.delete(f"/api/artifacts/{pub['id']}/pages/{page['id']}", headers=owner).status_code == 204
    assert blocked(wc)["code"] == "invalid_state" and blocked(wc)["message"]
    assert c.post(f"/api/artifacts/{pub['id']}/pages/{page['id']}/restore", headers=owner).status_code == 204
    assert blocked(wc) is None
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "manage"}, actor_id="analyst1")
    theirs = _open_page(env, pub, page, who="other").json()
    mine = c.get(f"{BASE}/{theirs['id']}", headers=env["other"]).json()
    assert mine["blocked"] is None
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, pub["id"], {"other1": "read"}, actor_id="analyst1")
    lowered = c.get(f"{BASE}/{theirs['id']}", headers=env["other"]).json()
    assert lowered["blocked"]["code"] == "insufficient_level"
    assert lowered["revision"] == theirs["revision"]
    after = c.get(f"{BASE}/{wc['id']}", headers=owner).json()
    assert after["revision"] == wc["revision"] and after["markdown"] == "# Details\n\nwords"


def test_a_token_retry_on_the_last_quota_slot_returns_the_existing_page_version(env, pages_switch, monkeypatch):
    from app.instance_config import artifacts_limits
    from src.artifacts.errors import QuotaExceeded
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import _utc_day, service
    from src.repositories import artifacts_repo

    pub, page = _home_and_page(env)
    svc = ArtifactPagesService(service())
    actor = {"id": "analyst1", "agent_id": None, "level": "owner"}
    args = {"actor": actor, "artifact_id": pub["id"], "page_id": page["id"], "markdown": "# Details\n\nnext"}
    first = svc.publish(**args, base_version=1, publish_token="wc:token:1")
    key = f"{pub['id']}:{service()._actor_key(actor)}"
    spent = artifacts_repo().read_counter("versions", key, _utc_day())
    capped = {**artifacts_limits(), "max_versions_per_day": spent}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)

    again = ArtifactPagesService(service()).publish(**args, base_version=1, publish_token="wc:token:1")
    assert again["number"] == first["number"]
    with pytest.raises(QuotaExceeded):
        ArtifactPagesService(service()).publish(**args, base_version=first["number"], publish_token="wc:token:2")
    assert artifacts_repo().read_counter("versions", key, _utc_day()) == spent
