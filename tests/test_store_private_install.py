"""The Private store tier is usable by its own author — and only by them.

``POST /api/store/entities/{id}/install`` used to refuse anything not
``approved``, so an entity kept Private (``access=private`` on upload, or the
builder's Private choice) could be authored, listed in its owner's Library, and
offered an "Add to Stack" button that always 409'd. The author may now install
their own ``hidden`` entity.

The exemption is narrow, and these tests are the fence around it. ``hidden`` is
written by TWO paths — the Private access choice and guardrail quarantine — so
the separator is the submission verdict, not the visibility status. Fixtures and
seed helpers are reused from ``test_admin_store_submissions`` rather than
recopied; that module owns the quarantine seed contract.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.db import close_system_db
from tests.test_admin_store_submissions import _create_user, _seed_quarantined_entity


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    """Same shape as the one in ``test_admin_store_submissions`` — declared here
    rather than imported, because importing a fixture by name trips ruff's F811
    on every test that takes it as a parameter."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    close_system_db()

    app = shared_app
    yield TestClient(app)
    close_system_db()


def test_own_private_entity_is_installable_by_its_author(web_client: TestClient):
    """The default path of the chat upload dialog: "Save to my Library" +
    "Add to my stack" with sharing off."""
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    # status='approved' → a hidden entity with NO blocking verdict, i.e. private
    # by choice rather than quarantined.
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "p1",
        status="approved",
    )

    r = web_client.post(
        f"/api/store/entities/{entity_id}/install",
        cookies=owner_cookies,
    )
    assert r.status_code == 200, r.text
    assert r.json()["installed"] is True


def test_others_private_entity_answers_like_a_missing_one(web_client: TestClient):
    owner_id, _owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "p2",
        status="approved",
    )

    _, other_cookies = _create_user(web_client, "other@x.com")
    for target in (entity_id, "0" * 32):
        r = web_client.post(
            f"/api/store/entities/{target}/install",
            cookies=other_cookies,
        )
        assert (r.status_code, r.json()["detail"]) == (404, "entity_not_found")
        r = web_client.get(
            f"/api/store/entities/{target}/status",
            cookies=other_cookies,
        )
        assert (r.status_code, r.json()["detail"]) == (404, "entity_not_found")


def test_own_quarantined_entity_still_refused(web_client: TestClient):
    """The guard that the exemption did not widen into "owner may install
    anything hidden". A bundle guardrail review REJECTED stays out of its own
    author's Stack — the case
    ``test_admin_store_submissions::test_install_quarantined_refused_for_non_admin``
    also pins from the admin side.
    """
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    # Default status='blocked_llm' → hidden AND rejected.
    entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "p3")

    r = web_client.post(
        f"/api/store/entities/{entity_id}/install",
        cookies=owner_cookies,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "entity_not_approved"


# ---------------------------------------------------------------------------
# Delete (#1177) — the same `hidden` disambiguation, on the other gate.
#
# `delete_entity` refused every non-approved/non-archived status for the owner.
# For a Private row that is permanent, not transient: `access='private'` writes
# `hidden` and nothing ever promotes it. The author could therefore never
# delete a plugin nobody else could even see.
# ---------------------------------------------------------------------------


def test_own_private_entity_is_archivable_by_its_author(web_client: TestClient):
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "d1",
        status="approved",
    )

    r = web_client.delete(
        f"/api/store/entities/{entity_id}",
        cookies=owner_cookies,
    )
    assert r.status_code == 204, r.text

    from src.repositories import store_entities_repo

    assert store_entities_repo().get(entity_id)["visibility_status"] == "archived"


def test_own_quarantined_entity_still_undeletable(web_client: TestClient):
    """The evidence-preservation the gate exists for: a bundle guardrail review
    REJECTED still cannot be erased by its submitter ahead of admin triage."""
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "d2")

    r = web_client.delete(
        f"/api/store/entities/{entity_id}",
        cookies=owner_cookies,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "quarantined_owner_cannot_delete"


def test_others_private_entity_still_undeletable(web_client: TestClient):
    owner_id, _owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "d3",
        status="approved",
    )

    _, other_cookies = _create_user(web_client, "other@x.com")
    r = web_client.delete(
        f"/api/store/entities/{entity_id}",
        cookies=other_cookies,
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "entity_not_found"


def test_hard_delete_stays_admin_only_for_own_private(web_client: TestClient):
    """The exemption unlocks the soft archive, not the admin-only purge."""
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "d4",
        status="approved",
    )

    r = web_client.delete(
        f"/api/store/entities/{entity_id}?hard=true",
        cookies=owner_cookies,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "hard_delete_admin_only"


# ---------------------------------------------------------------------------
# Detail feed (#1178) — the install button reads `installable`, which the
# server resolves with the same predicate as the install gate. Deriving it in
# JS from `visibility_status` alone is what locked the button permanently.
# ---------------------------------------------------------------------------


def test_detail_marks_own_private_entity_installable(web_client: TestClient):
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "i1",
        status="approved",
    )

    r = web_client.get(
        f"/api/marketplace/flea/{entity_id}/detail",
        cookies=owner_cookies,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["visibility_status"] == "hidden"
    assert body["installable"] is True


def test_detail_marks_own_quarantined_entity_not_installable(web_client: TestClient):
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "i2")

    r = web_client.get(
        f"/api/marketplace/flea/{entity_id}/detail",
        cookies=owner_cookies,
    )
    assert r.status_code == 200, r.text
    assert r.json()["installable"] is False


def test_viewer_offers_archive_on_an_own_private_entity(web_client: TestClient):
    """The page's Archive control reads `own_private` from the viewer API, so
    the flag and the DELETE endpoint must agree for a skill and for a plugin
    reached through the real Private upload path (#1177)."""
    import io
    import json
    import zipfile

    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    skill_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "page1", status="approved")

    desc = "Description long enough to clear the content checks comfortably."
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            ".claude-plugin/plugin.json",
            json.dumps({"name": "priv-plugin", "description": desc, "version": "0.1"}),
        )
        zf.writestr("skills/dummy/SKILL.md", f"---\nname: dummy\ndescription: {desc}\n---\n\n" + "Body text. " * 40)
    created = web_client.post(
        "/api/store/entities",
        files={"file": ("p.zip", buf.getvalue(), "application/zip")},
        data={"type": "plugin", "name": "priv-plugin", "description": desc, "access": "private"},
        cookies=owner_cookies,
    )
    assert created.status_code == 201, created.text
    plugin_id = created.json()["id"]

    for entity_id in (skill_id, plugin_id):
        viewer = web_client.get(f"/api/marketplace/flea/{entity_id}/viewer", cookies=owner_cookies)
        assert viewer.status_code == 200, viewer.text
        assert viewer.json()["own_private"] is True
        assert web_client.delete(f"/api/store/entities/{entity_id}", cookies=owner_cookies).status_code == 204


def test_failed_archive_rollback_keeps_a_private_entity_private(web_client: TestClient, monkeypatch):
    """A disk error during archive must not publish the thing being archived.

    The soft-archive path renames the baked tree after flipping the row, and
    reverts the row if that rename raises. The revert used to hardcode
    ``'approved'`` — accurate while only an approved row could reach it, but
    #1177 lets the author archive their own Private (``hidden``) row, and
    reverting THAT to ``approved`` publishes a private entity to the whole
    organization off an error the author only sees as a 500 (Devin Review on
    #1196). The revert now restores the row's actual pre-archive status.
    """
    from src.repositories import store_entities_repo

    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(
        owner_id,
        "owner@x.com",
        "rollback1",
        status="approved",
    )
    assert store_entities_repo().get(entity_id)["visibility_status"] == "hidden", (
        "premise: the own-Private row sits at 'hidden'"
    )

    from app.api import store as store_api

    def _boom(**kwargs):
        raise OSError("disk went away mid-rename")

    monkeypatch.setattr(store_api, "_rename_baked_tree", _boom)

    r = web_client.delete(f"/api/store/entities/{entity_id}", cookies=owner_cookies)
    assert r.status_code == 500, r.text

    after = store_entities_repo().get(entity_id)["visibility_status"]
    assert after == "hidden", f"a failed archive published the private entity as {after!r}"


def test_viewer_still_locks_a_genuinely_quarantined_entity(web_client: TestClient):
    """The other half of the same gate: the page must keep refusing where the
    API refuses, or the owner gets a live button that 403s."""
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "page2")

    viewer = web_client.get(f"/api/marketplace/flea/{entity_id}/viewer", cookies=owner_cookies)
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["own_private"] is False
    assert web_client.delete(f"/api/store/entities/{entity_id}", cookies=owner_cookies).status_code != 204


def test_detail_installable_agrees_with_the_install_endpoint(web_client: TestClient):
    """The whole point of resolving it server-side: button and endpoint cannot
    disagree. Asserted as a pair so a future edit to either one has to move
    both."""
    owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
    for name, status in (("i3", "approved"), ("i4", "blocked_llm")):
        entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", name, status=status)
        detail = web_client.get(
            f"/api/marketplace/flea/{entity_id}/detail",
            cookies=owner_cookies,
        ).json()
        install = web_client.post(
            f"/api/store/entities/{entity_id}/install",
            cookies=owner_cookies,
        )
        assert detail["installable"] is (install.status_code == 200), (
            f"{name}: detail says installable={detail['installable']} but install returned {install.status_code}"
        )
