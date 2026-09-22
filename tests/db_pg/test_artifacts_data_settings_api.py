"""``GET/PUT /api/artifacts/{id}/data-settings``, ``GET .../data`` and
``POST .../data/refresh`` (Task 4, spec §2.1/§2.3/§6).

Postgres-only by necessity — every ``publications*``/``artifact_data`` table
is PG-only (A3 ratchet); ``seeded_app_both`` skips the DuckDB side, which
gets its own typed-501 pin in ``tests/test_publications_api.py``.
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


def _service_account(admin_headers, client, group_ids):
    r = client.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-1"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    r2 = client.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids},
        headers=admin_headers,
    )
    assert r2.status_code == 200, r2.text
    return account_id


def test_data_settings_roundtrip(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}/data-settings", headers=tok)
    assert r.status_code == 200 and r.json()["data_mode"] == "none"

    account_id = _service_account(admin_tok, c, [])
    r2 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["data_mode"] == "shared"
    assert r2.json()["share_generation"] >= 1


def test_data_settings_shared_needs_audience_coverage(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok, admin_tok = (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="sales-team")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")

    r = c.put(
        "/api/sharing/publication/" + pub["id"],
        json={"group_ids": [group["id"]]},
        headers=tok,
    )
    assert r.status_code == 200, r.text

    account_id = _service_account(admin_tok, c, [])  # empty audience
    r2 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r2.status_code == 409
    assert r2.json()["detail"]["error"] == "audience_exceeded"

    # Widen the audience — now it's accepted.
    c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": [group["id"]]},
        headers=admin_tok,
    )
    r3 = c.put(
        f"/api/artifacts/{pub['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r3.status_code == 200, r3.text


def test_get_data_manifest_and_refresh_enqueue(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Dash"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}/data", headers=tok)
    assert r.status_code == 200
    assert r.json()["mode"] == "none"
    assert r.json()["snapshots"] == {}

    # enqueue_refresh does not itself gate on data_mode — the JOB does
    # (LiveDataService.refresh_shared -> data_mode_mismatch), so the route
    # always accepts and returns a job id; a caller sees the mode mismatch
    # via the job's own status.
    r2 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r2.status_code == 202, r2.text
    assert r2.json()["job_id"]

    # A second refresh call before the first job runs dedupes onto it.
    r3 = c.post(f"/api/artifacts/{pub['id']}/data/refresh", headers=tok)
    assert r3.status_code == 202
    assert r3.json()["job_id"] == r2.json()["job_id"]
