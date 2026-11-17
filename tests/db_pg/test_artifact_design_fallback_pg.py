from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

HOST = "hub.agnes.example.com"
OWNER = "ds-fallback-owner"


@pytest.fixture
def client(shared_app, pg_engine_at_head, tmp_path, monkeypatch) -> TestClient:
    config = {"enabled": True, "host": HOST, "external_access": "allow", "default_visibility": "instance"}
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES (:id, :e, :n, now()) ON CONFLICT DO NOTHING"
            ),
            {"id": OWNER, "e": "ds-fallback-owner@example.com", "n": "Dana Owner"},
        )
    return TestClient(shared_app, base_url=f"https://{HOST}")


def _assert_fallback(response) -> None:
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    assert response.headers["cache-control"] == "no-store"
    assert response.text.strip()


def test_a_missing_design_system_stylesheet_falls_back_instead_of_404(client):
    _assert_fallback(client.get("/ds/ds_not_on_this_instance/css?v=2"))
    assert client.get("/ds/ds_not_on_this_instance/css?mode=sepia").status_code == 400


def test_a_design_system_without_the_requested_version_falls_back(client):
    from src.repositories import design_systems_repo

    ref = design_systems_repo().create(slug="no-versions", name="No versions", description=None, owner_user_id=OWNER)[
        "id"
    ]
    _assert_fallback(client.get(f"/ds/{ref}/css"))
    _assert_fallback(client.get(f"/ds/{ref}/css?v=3"))
