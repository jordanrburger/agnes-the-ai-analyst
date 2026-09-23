"""Publications main-origin REST API — real Postgres, real repos, real gating.

PG-side by necessity: every ``publications*`` / ``design_system*`` table is
Postgres-only (A3 PG-first ratchet), so this is the only backend any of this
can run against end-to-end. Pattern follows ``tests/db_pg/test_issues_api_pg.py``:
``state_backend``/``seeded_app_both`` parametrize both backends and every
test skips on ``duckdb`` — the DuckDB side's fail-clean (typed 501) contract
is pinned in ``tests/test_publications_api.py``.

The object store is a :class:`tests.artifacts.fakes.FakeObjectStore`
patched in for ``src.artifacts.store.publications_object_store`` — the
blob layer is not what this file tests (that is
``tests/publications/test_service.py``); ONE fake instance per test so
blobs written by one request are still there for the next.
"""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.publications_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _publications_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_PUBLICATIONS_EXTERNAL_ACCESS", "allow")


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Publications tables are Postgres-only (A3 ratchet)")


def _other_user(state_backend):
    from src.repositories import users_repo

    users_repo().create(id="other1", email="other@test.com", name="Other")
    from app.auth.jwt import create_access_token

    return create_access_token("other1", "other@test.com")


def test_create_and_read_roundtrip(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.post("/api/artifacts", json={"markdown": "# Q3\n\nbody text"}, headers=tok)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["head_version"] == 1
    assert body["title"] == "Q3"
    assert body["url"] == f"https://hub.agnes.example.com/p/{body['share_id']}"
    assert "password_hash" not in body and body["has_password"] is False
    assert fake_store.objects  # the built HTML actually landed in the store

    r2 = c.get(f"/api/artifacts/{body['id']}", headers=tok)
    assert r2.status_code == 200 and r2.json()["title"] == "Q3"


def test_non_visible_publication_is_404_not_403(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other_tok = _auth(_other_user(state_backend))

    pub = c.post("/api/artifacts", json={"markdown": "# Private"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}", headers=other_tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "publication_not_found"

    # An unknown id gets the same shape — no existence leak either way.
    unknown = c.get("/api/artifacts/does-not-exist", headers=tok)
    assert unknown.status_code == 404 and unknown.json()["detail"]["error"] == "publication_not_found"


def test_visibility_public_refused_when_external_access_denied(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    monkeypatch.setenv("AGNES_PUBLICATIONS_EXTERNAL_ACCESS", "deny")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    r = c.put(f"/api/artifacts/{pub['id']}/visibility", json={"visibility": "public"}, headers=tok)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "external_access_denied"


def test_version_submit_promote_and_diff(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# v1\n\nhello"}, headers=tok).json()

    v2 = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# v1\n\nhello world", "base_version": 1},
        headers=tok,
    )
    assert v2.status_code == 201, v2.text
    assert v2.json()["number"] == 2 and v2.json()["state"] == "live"  # owner submit is live immediately

    versions = c.get(f"/api/artifacts/{pub['id']}/versions", headers=tok).json()
    assert {v["number"] for v in versions["data"]} == {1, 2}

    diff = c.get(f"/api/artifacts/{pub['id']}/diff/1..2", headers=tok)
    assert diff.status_code == 200 and "world" in diff.text

    bad_spec = c.get(f"/api/artifacts/{pub['id']}/diff/nope", headers=tok)
    assert bad_spec.status_code == 400


def test_comment_lifecycle(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": "<p>Revenue grew 12%</p>"}, headers=tok).json()

    bad_anchor = c.post(
        f"/api/artifacts/{pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "fell"}, "body": "?"},
        headers=tok,
    )
    assert bad_anchor.status_code == 422 and bad_anchor.json()["detail"]["error"] == "anchor_not_found"

    thread = c.post(
        f"/api/artifacts/{pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "grew 12%"}, "body": "source?"},
        headers=tok,
    )
    assert thread.status_code == 201, thread.text
    tid = thread.json()["id"]

    reply = c.post(f"/api/artifacts/{pub['id']}/comments/{tid}/replies", json={"body": "here"}, headers=tok)
    assert reply.status_code == 201

    listed = c.get(f"/api/artifacts/{pub['id']}/comments", headers=tok).json()
    assert listed["data"][0]["id"] == tid and len(listed["data"][0]["replies"]) == 1

    addressed = c.patch(
        f"/api/artifacts/{pub['id']}/comments/{tid}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=tok,
    )
    assert addressed.status_code == 200, addressed.text
    assert addressed.json()["status"] == "addressed" and addressed.json()["addressed_in_version"] == 1

    doc = c.post(f"/api/artifacts/{pub['id']}/comments", json={"body": "# Whole-document notes"}, headers=tok)
    assert doc.status_code == 201, doc.text and doc.json()["kind"] == "document"
    one = c.get(f"/api/artifacts/{pub['id']}/comments/{doc.json()['id']}", headers=tok)
    assert one.status_code == 200 and one.json()["body"] == "# Whole-document notes"
    listed = c.get(f"/api/artifacts/{pub['id']}/comments?status=open", headers=tok).json()
    assert [t["id"] for t in listed["data"]] == [doc.json()["id"]]

    deleted = c.delete(f"/api/artifacts/{pub['id']}/comments/{tid}", headers=tok)
    assert deleted.status_code == 204


def test_invitations_are_gone(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    assert c.post(f"/api/artifacts/{pub['id']}/invitations", json={"name": "A"}, headers=tok).status_code in (404, 405)


def test_trash_restore_purge_cycle(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    purge_before_trash = c.delete(f"/api/artifacts/{pub['id']}/purge", headers=tok)
    assert purge_before_trash.status_code == 409 and purge_before_trash.json()["detail"]["error"] == "invalid_state"

    trashed = c.delete(f"/api/artifacts/{pub['id']}", headers=tok)
    assert trashed.status_code == 204
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["status"] == "trashed"

    restored = c.post(f"/api/artifacts/{pub['id']}/restore", headers=tok)
    assert restored.status_code == 200 and restored.json()["status"] == "draft"

    trashed_again = c.delete(f"/api/artifacts/{pub['id']}", headers=tok)
    assert trashed_again.status_code == 204

    purged = c.delete(f"/api/artifacts/{pub['id']}/purge", headers=tok)
    assert purged.status_code == 204
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 404


def test_admin_usage_and_transfer_ownership(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    tok, admin_tok = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    other_tok = _auth(_other_user(state_backend))

    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    forbidden = c.get("/api/admin/artifacts/usage", headers=tok)
    assert forbidden.status_code == 403

    usage = c.get("/api/admin/artifacts/usage", headers=admin_tok)
    assert usage.status_code == 200
    body = usage.json()
    assert body["instance"]["publications"] >= 1
    owner_ids = {o["owner_user_id"] for o in body["owners"]}
    assert "analyst1" in owner_ids

    transfer = c.post(
        f"/api/admin/artifacts/{pub['id']}/transfer-ownership",
        json={"new_owner_user_id": "other1"},
        headers=admin_tok,
    )
    assert transfer.status_code == 200 and transfer.json()["owner_user_id"] == "other1"

    # Ownership actually moved: the old owner loses access, the new one gets it.
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/{pub['id']}", headers=other_tok).status_code == 200


def test_design_system_lifecycle(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    created = c.post("/api/design-systems", json={"slug": "house", "name": "House style"}, headers=tok)
    assert created.status_code == 201, created.text
    ds = created.json()
    assert ds["id"].startswith("ds_") and ds["head_version"] is None

    bundle = {
        "tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}},
        "roles": {},
        "guidance": "# Corp\n\nUse bars.",
        "components": [],
    }
    version = c.post(f"/api/design-systems/{ds['slug']}/versions", json={"bundle": bundle}, headers=tok)
    assert version.status_code == 201, version.text
    assert version.json()["number"] == 1
    assert fake_store.objects  # the bundle landed in the object store

    fetched = c.get(f"/api/design-systems/{ds['id']}", headers=tok)
    assert fetched.status_code == 200
    assert fetched.json()["head_version"] is None or len(fetched.json()["versions"]) == 1

    executable = {**bundle, "components": [{"name": "bad", "html": "<script>alert(1)</script>"}]}
    refused = c.post(f"/api/design-systems/{ds['slug']}/versions", json={"bundle": executable}, headers=tok)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "component_executable"

    other_tok = _auth(_other_user(state_backend))
    forbidden_update = c.put(f"/api/design-systems/{ds['slug']}", json={"name": "Nope"}, headers=other_tok)
    assert forbidden_update.status_code == 403

    deleted = c.delete(f"/api/design-systems/{ds['slug']}", headers=tok)
    assert deleted.status_code == 204
    assert c.get(f"/api/design-systems/{ds['slug']}", headers=tok).status_code == 404
