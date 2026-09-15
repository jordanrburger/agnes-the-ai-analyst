"""`POST /api/admin/design-systems/import-examples` against real Postgres.

The design-system tables are Postgres-only (A3 ratchet), so this is the only
backend the import can actually run on end to end. Same shape as
``tests/db_pg/test_publications_api_pg.py``: ``state_backend`` /
``seeded_app_both`` parametrize both backends and every test skips on
``duckdb``, whose typed-501 contract is pinned in
``tests/test_design_systems_import_examples.py``.
"""

from __future__ import annotations

import pytest

from tests.publications.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.publications.store.publications_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _publications_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Design-system tables are Postgres-only (A3 ratchet)")


def test_import_creates_every_starter_system_with_a_head_version(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    expected = sorted(e["slug"] for e in load_example_design_systems())

    r = c.post("/api/admin/design-systems/import-examples", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["imported"]) == expected
    assert body["skipped"] == []

    listed = c.get("/api/design-systems", headers=admin).json()["data"]
    assert sorted(d["slug"] for d in listed) == expected
    # A starter system with no version would be unusable from the New
    # publication dialog, so the bundle must land as v1.
    for d in listed:
        assert d["head_version"] == 1, d["slug"]
        assert d["name"]
    assert len(fake_store.objects) == len(expected)


def test_import_is_idempotent_and_reports_what_it_skipped(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    expected = sorted(e["slug"] for e in load_example_design_systems())

    first = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert sorted(first["imported"]) == expected

    second = c.post("/api/admin/design-systems/import-examples", headers=admin)
    assert second.status_code == 200, second.text
    assert second.json() == {"imported": [], "skipped": expected}
    # Nothing new written the second time round.
    assert len(fake_store.objects) == len(expected)


def test_import_leaves_an_existing_slug_untouched(state_backend, seeded_app_both, fake_store):
    """An admin who already hand-made `tech-docs` keeps THEIR row — the
    bootstrap never overwrites work somebody did."""
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])

    mine = c.post("/api/design-systems", json={"slug": "tech-docs", "name": "Mine, thanks"}, headers=admin)
    assert mine.status_code == 201, mine.text

    body = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert "tech-docs" in body["skipped"] and "tech-docs" not in body["imported"]
    assert c.get("/api/design-systems/tech-docs", headers=admin).json()["name"] == "Mine, thanks"


def test_import_is_admin_only(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    r = c.post("/api/admin/design-systems/import-examples", headers=_auth(seeded_app_both["analyst_token"]))
    assert r.status_code == 403, r.text


def test_import_writes_one_audit_row_per_created_design_system(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems
    from src.repositories import audit_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)

    rows, _cursor = audit_repo().query(action="design_system.create", limit=500)
    assert len(rows) == len(load_example_design_systems())
