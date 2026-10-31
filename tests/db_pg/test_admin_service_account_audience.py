"""``PUT/GET /api/admin/service-accounts/{id}/artifact-audience`` (Task 4,
spec §2.1/§2.3) — admin-only, 404 for a human (non-service) user.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("service accounts are Postgres-only (A3 ratchet)")


def test_set_and_get_audience(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])

    created = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-a"}, headers=admin)
    assert created.status_code == 201
    account_id = created.json()["id"]

    r = c.get(f"/api/admin/service-accounts/{account_id}/artifact-audience", headers=admin)
    assert r.status_code == 200
    assert r.json()["group_ids"] is None

    groups = sorted(
        c.post("/api/admin/groups", json={"name": name}, headers=admin).json()["id"] for name in ("svc-g1", "svc-g2")
    )
    r2 = c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": groups},
        headers=admin,
    )
    assert r2.status_code == 200
    assert sorted(r2.json()["group_ids"]) == groups

    r3 = c.get(f"/api/admin/service-accounts/{account_id}/artifact-audience", headers=admin)
    assert sorted(r3.json()["group_ids"]) == groups

    # None clears it back out — distinct from [] ("may serve no group").
    r4 = c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": None},
        headers=admin,
    )
    assert r4.status_code == 200
    assert r4.json()["group_ids"] is None


def test_requires_admin(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, analyst = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.put(
        "/api/admin/service-accounts/does-not-matter/artifact-audience",
        json={"group_ids": []},
        headers=analyst,
    )
    assert r.status_code == 403


def test_404_for_a_human_user(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    r = c.put(
        "/api/admin/service-accounts/analyst1/artifact-audience",
        json={"group_ids": []},
        headers=admin,
    )
    assert r.status_code == 404
