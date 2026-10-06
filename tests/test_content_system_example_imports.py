from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")


def test_import_examples_requires_admin(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/content-systems/import-examples", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403, r.text


def test_import_examples_is_typed_501_on_duckdb_backend(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/content-systems/import-examples", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_import_examples_is_404_when_artifacts_are_disabled(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    r = seeded_app["client"].post(
        "/api/admin/content-systems/import-examples", headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 404, r.text
