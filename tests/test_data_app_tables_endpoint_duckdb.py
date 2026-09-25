"""RBAC + PG-gate contract for the app-owned tables surface, DuckDB side.

``data_app_tables`` is a Postgres-only table (A3 PG-first ratchet —
``CLAUDE.md`` -> "Dual-backend discipline"). This file runs against the
DEFAULT (DuckDB-backed) app fixture, so it pins the two things that must
hold there:

* with ``data_apps.enabled`` off, every route 404s ``data_apps_disabled``
  BEFORE anything else — mirrors
  ``tests/test_semantic_health_mutes_endpoint.py``'s sibling gate; and
* once the feature is on and the caller is an owner (here, admin1 owns the
  seeded app directly, so the owner-vs-Admin distinction doesn't even come
  into it), every route answers a typed ``501 requires_postgres_backend`` —
  never a 500, never a validation error about a field the instance could
  not have used.

The behaviour itself (declare/append/delete against a real declaration and
real parquet) lives in ``tests/db_pg/test_data_app_tables_api_pg.py``, where
a Postgres backend exists to serve it.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _assert_typed_501(resp) -> None:
    assert resp.status_code == 501, resp.text
    body = resp.json()
    assert body["error"] == "requires_postgres_backend"


@pytest.fixture
def data_apps_enabled(tmp_path, monkeypatch):
    """Flip ``data_apps.enabled`` on via the env override — no instance.yaml
    overlay file needed, mirroring the other DuckDB-side data-apps tests'
    ``AGNES_DATA_APPS_ENABLED`` usage.
    """
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from app import instance_config

    instance_config._instance_config = None
    yield
    instance_config._instance_config = None


@pytest.fixture
def owned_app(seeded_app, data_apps_enabled):
    """A `data_apps` row owned by `admin1` — DuckDB-backed, dual-sided repo,
    unaffected by the A3 freeze (only `data_app_tables` is PG-only)."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(slug="ownedapp", name="Owned App", owner_user_id="admin1")
    finally:
        conn.close()
    return "ownedapp"


class TestFeatureGateComesFirst:
    """`data_apps.enabled` off -> 404 `data_apps_disabled`, before RBAC or
    the PG-only gate ever run."""

    @pytest.fixture(autouse=True)
    def _pin_duckdb_backend(self, duckdb_backend_pinned):
        """Resolve DuckDB regardless of a `tests/db_pg/` test having run
        earlier in this worker process (issue #1658)."""

    def test_listing_404s_when_disabled(self, seeded_app):
        resp = seeded_app["client"].get("/api/data-apps/anyapp/tables", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"] == "data_apps_disabled"

    def test_declare_404s_when_disabled(self, seeded_app):
        resp = seeded_app["client"].put(
            "/api/data-apps/anyapp/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "data_apps_disabled"

    def test_delete_404s_when_disabled(self, seeded_app):
        resp = seeded_app["client"].delete(
            "/api/data-apps/anyapp/tables/answers", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "data_apps_disabled"


class TestTheDuckDbInstanceFailsClean:
    """Not "does not work" — fails in the ONE documented way the parity
    sweeps' ``assert_pg_only_exemptions_fail_clean`` accepts, for a caller
    who has already cleared the feature gate and RBAC."""

    @pytest.fixture(autouse=True)
    def _pin_duckdb_backend(self, duckdb_backend_pinned):
        """Resolve DuckDB regardless of a `tests/db_pg/` test having run
        earlier in this worker process (issue #1658)."""

    def test_list_answers_a_typed_501(self, seeded_app, owned_app):
        resp = seeded_app["client"].get(f"/api/data-apps/{owned_app}/tables", headers=_auth(seeded_app["admin_token"]))
        _assert_typed_501(resp)

    def test_show_answers_a_typed_501(self, seeded_app, owned_app):
        resp = seeded_app["client"].get(
            f"/api/data-apps/{owned_app}/tables/answers", headers=_auth(seeded_app["admin_token"])
        )
        _assert_typed_501(resp)

    def test_declare_answers_a_typed_501_even_with_a_valid_body(self, seeded_app, owned_app):
        """The PG gate fires from inside the service layer regardless of how
        far pure validation got — a well-formed declaration still 501s."""
        resp = seeded_app["client"].put(
            f"/api/data-apps/{owned_app}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(seeded_app["admin_token"]),
        )
        _assert_typed_501(resp)

    def test_append_answers_a_typed_501(self, seeded_app, owned_app):
        resp = seeded_app["client"].post(
            f"/api/data-apps/{owned_app}/tables/answers/rows",
            json={"rows": [{"q1": "a"}]},
            headers=_auth(seeded_app["admin_token"]),
        )
        _assert_typed_501(resp)

    def test_delete_answers_a_typed_501(self, seeded_app, owned_app):
        resp = seeded_app["client"].delete(
            f"/api/data-apps/{owned_app}/tables/answers", headers=_auth(seeded_app["admin_token"])
        )
        _assert_typed_501(resp)
