from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
BASE = f"https://{HOST}"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def client(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only surfaces (A3 ratchet)")
    return seeded_app_both["client"]


def _assert_fallback(response) -> None:
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    assert response.headers["cache-control"] == "no-store"
    assert response.text.strip()


def test_a_missing_design_system_stylesheet_falls_back_instead_of_404(client):
    _assert_fallback(client.get(f"{BASE}/ds/ds_not_on_this_instance/css?v=2"))
    assert client.get(f"{BASE}/ds/ds_not_on_this_instance/css?mode=sepia").status_code == 400


def test_a_design_system_without_the_requested_version_falls_back(client):
    from src.repositories import design_systems_repo

    created = design_systems_repo().create(
        slug="no-versions", name="No versions", description=None, owner_user_id="analyst1"
    )
    _assert_fallback(client.get(f"{BASE}/ds/{created['id']}/css"))
    _assert_fallback(client.get(f"{BASE}/ds/{created['id']}/css?v=3"))
