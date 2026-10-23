from __future__ import annotations

import pytest

from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)


def _h(app):
    return {"Authorization": f"Bearer {app['admin_token']}"}


def test_slug_of_a_deleted_domain_answers_409(seeded_app_both, state_backend):  # noqa: F811
    client = seeded_app_both["client"]
    created = client.post("/api/admin/memory-domains", json={"name": "Gone", "slug": "gone-dom"}, headers=_h(seeded_app_both))
    assert created.status_code == 201
    deleted = client.delete(f"/api/admin/memory-domains/{created.json()['id']}", headers=_h(seeded_app_both))
    assert deleted.status_code in (200, 204)

    again = client.post("/api/admin/memory-domains", json={"name": "Gone", "slug": "gone-dom"}, headers=_h(seeded_app_both))
    assert again.status_code == 409
    assert again.json()["detail"] == "slug_exists"

    sugg = client.post(
        "/api/memory-domain-suggestions",
        json={"name": "Gone again"},
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
    )
    approve = client.post(
        f"/api/admin/memory-domain-suggestions/{sugg.json()['id']}/approve",
        json={"slug": "gone-dom"},
        headers=_h(seeded_app_both),
    )
    assert approve.status_code == 409
    assert approve.json()["detail"] == "slug_exists"
