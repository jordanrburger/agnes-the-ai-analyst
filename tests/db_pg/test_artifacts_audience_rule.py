"""The audience rule: sharing a ``shared``-mode artifact beyond its backing
account's ``artifact_audience`` is refused, from BOTH directions (Task 4,
spec §2.1/§2.3) — and every successful publication share bumps
``share_generation``.
"""

from __future__ import annotations

import pytest

from app.artifacts.access import audience_ok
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
        pytest.skip("Publications/service-account tables are Postgres-only (A3 ratchet)")


# -- unit: audience_ok ------------------------------------------------------


def test_audience_ok_true_when_not_shared():
    assert audience_ok({"data_mode": "none"}, ["g1"]) is True
    assert audience_ok({"data_mode": "viewer"}, ["g1"]) is True


def test_audience_ok_false_without_identity_when_shared():
    assert audience_ok({"data_mode": "shared", "data_identity_user_id": None}, ["g1"]) is False


# -- integration: sharing API refuses beyond the audience -------------------


def _account_with_audience(client, admin_headers, group_ids, slug="svc-aud"):
    r = client.post("/api/admin/service-accounts", json={"name": "svc", "slug": slug}, headers=admin_headers)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    r2 = client.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids},
        headers=admin_headers,
    )
    assert r2.status_code == 200, r2.text
    return account_id


def test_share_refused_beyond_audience_and_generation_bumps(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="finance")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    generation_0 = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok).json()["share_generation"]

    # Sharing to a group is fine while data is not `shared` at all.
    shared = c.put(
        f"/api/sharing/publication/{pub['id']}",
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text

    # Now switching to `shared` with an account whose audience does not
    # cover the group already shared with is refused from the SETTINGS side.
    account_id = _account_with_audience(c, admin, [])  # no audience at all
    settings = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert settings.status_code == 409, settings.text
    assert settings.json()["detail"]["error"] == "audience_exceeded"

    # Widen the account's audience to cover that group — settings now accept.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"]]},
        headers=admin,
    )
    ok = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text
    generation_1 = ok.json()["share_generation"]
    assert generation_1 > generation_0

    # Narrow the audience back down, THEN try to widen the SHARE beyond it
    # via the sharing API — same rule, opposite direction.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": []},
        headers=admin,
    )
    other_group = user_groups_repo().create(name="ops-2")
    user_group_members_repo().add_member("analyst1", other_group["id"], source="test")
    r = c.put(
        f"/api/sharing/publication/{pub['id']}",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=tok,
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"

    # Widen the audience to cover both groups — sharing now succeeds and
    # bumps share_generation again.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=admin,
    )
    r2 = c.put(
        f"/api/sharing/publication/{pub['id']}",
        json={"group_ids": [group["id"], other_group["id"]]},
        headers=tok,
    )
    assert r2.status_code == 200, r2.text

    generation_2 = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok).json()["share_generation"]
    assert generation_2 > generation_1


def test_share_unaffected_when_data_mode_not_shared(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="ops")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()
    r = c.put(
        f"/api/sharing/publication/{pub['id']}",
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert r.status_code == 200, r.text
