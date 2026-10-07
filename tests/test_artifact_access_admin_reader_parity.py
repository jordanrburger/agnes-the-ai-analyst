from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.test_artifact_access_request_redirects import (
    MAIN_URL,
    PAGE,
    SHARE,
    _revoke,
    artifact,
    artifacts_on,
    coordination_reset,
    hosts,
    instance_artifact,
    reader_state,
)

__all__ = [
    "artifact",
    "artifacts_on",
    "coordination_reset",
    "hosts",
    "instance_artifact",
    "reader_state",
]

MINE = f"/api/artifacts/access-requests/mine?share_id={SHARE}"


@pytest.fixture
def admin(hosts, shared_app, seeded_app) -> TestClient:
    return TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["admin_token"]})


class _NoRequests:
    def pending_for(self, artifact_id, user_id):
        return None

    def latest_for(self, artifact_id, user_id, status=None):
        return None


def test_admin_without_grant_gets_the_request_form(hosts, admin, monkeypatch):
    monkeypatch.setattr("src.artifacts.access_requests._repo", lambda: _NoRequests())
    _revoke()
    response = admin.get(MINE)
    assert response.status_code == 200
    assert response.json()["state"] == "form"


def test_admin_without_grant_handoff_lands_on_the_request_page(hosts, admin):
    _revoke()
    response = admin.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == PAGE


def test_admin_who_owns_the_artifact_still_has_access(hosts, admin, monkeypatch):
    from src.repositories import artifacts_repo

    class _Service:
        def reader_urls(self, artifact):
            return {"url": "https://reader.example.com/p/x"}

    monkeypatch.setattr("app.api.artifacts_access_requests.service", lambda: _Service())
    artifacts_repo().artifact["owner_user_id"] = "admin1"
    response = admin.get(MINE)
    assert response.json()["state"] == "has_access"
