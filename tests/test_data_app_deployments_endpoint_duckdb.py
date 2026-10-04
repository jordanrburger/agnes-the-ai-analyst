from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _assert_typed_501(resp) -> None:
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"


@pytest.fixture
def data_apps_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from app import instance_config

    instance_config._instance_config = None
    yield
    instance_config._instance_config = None


@pytest.fixture
def owned_app(seeded_app, data_apps_enabled):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(slug="ownedapp", name="Owned App", owner_user_id="admin1")
    finally:
        conn.close()
    return "ownedapp"


@pytest.fixture(autouse=True)
def _pin_duckdb_backend(duckdb_backend_pinned):
    pass


def test_list_404s_when_disabled(seeded_app):
    resp = seeded_app["client"].get("/api/data-apps/anyapp/deployments", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 404
    assert resp.json()["detail"] == "data_apps_disabled"


def test_list_answers_a_typed_501(seeded_app, owned_app):
    _assert_typed_501(
        seeded_app["client"].get(f"/api/data-apps/{owned_app}/deployments", headers=_auth(seeded_app["admin_token"]))
    )


def test_show_answers_a_typed_501(seeded_app, owned_app):
    _assert_typed_501(
        seeded_app["client"].get(f"/api/data-apps/{owned_app}/deployments/x", headers=_auth(seeded_app["admin_token"]))
    )


def test_rollback_answers_a_typed_501(seeded_app, owned_app):
    _assert_typed_501(
        seeded_app["client"].post(
            f"/api/data-apps/{owned_app}/deployments/x/rollback", headers=_auth(seeded_app["admin_token"])
        )
    )


def test_get_app_still_works_and_has_no_last_deployment(seeded_app, owned_app):
    resp = seeded_app["client"].get(f"/api/data-apps/{owned_app}", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["last_deployment"] is None
