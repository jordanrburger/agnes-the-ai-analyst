"""Ask Agnes in Artifacts, phase 1, Task 2 — the two main-origin read routes
that expose an artifact's content and one live-data query to the caller
(``GET .../content``, ``GET .../data/{name}``). Both are thin adapters over
``src/artifacts/agent_access.py`` (Task 1); these tests pin the routing and
gating wiring, not the module's own gate logic (covered elsewhere).

Uses the same DuckDB-side, service-faked harness as ``tests/test_artifacts_
api.py`` — see its module docstring for why. A non-owner reader here is a
caller of an ``instance``/``everyone`` artifact (the fake ``_require_read``
override only distinguishes owner vs. instance-everyone-read, never a group
grant), which is exactly the "read but not manage" level these tests need.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.test_artifacts_api import (  # noqa: F401 -- reused fixtures
    auth_headers,
    client,
    created_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    other_user_headers,
)


@pytest.fixture
def public_pub(client: TestClient, auth_headers) -> dict:  # noqa: F811
    """An artifact any signed-in caller may read (``instance``/``everyone``),
    so a non-owner reaches ``level="read"`` — never ``manage`` — through the
    fake gate."""
    r = client.post(
        "/api/artifacts",
        json={
            "markdown": "# Public\n\nsome body text",
            "visibility": "instance",
            "instance_audience": "everyone",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


class _FakeLive:
    """Stand-in for ``LiveDataService`` — records the ``viewer`` it was
    called with, so the route's forwarding can be asserted without a real
    ``LiveDataService`` (which would need a Postgres-backed repo)."""

    def __init__(self, snapshot: dict | None) -> None:
        self._snapshot = snapshot
        self.calls: list[dict] = []

    def snapshot(self, artifact: dict, name: str, *, viewer: dict | None = None) -> dict | None:
        self.calls.append({"name": name, "viewer_id": (viewer or {}).get("id")})
        return self._snapshot

    def manifest(self, artifact: dict):
        return _EmptyManifest()


class _EmptyManifest:
    def get(self, name: str):
        return None


def test_content_returns_the_agent_version_for_a_reader(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    r = client.get(f"/api/artifacts/{public_pub['id']}/content", headers=other_user_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == public_pub["head_version"] == 1
    assert body["representation"] == "author_markdown"
    assert "some body text" in body["content"]


def test_content_of_a_named_version(client: TestClient, auth_headers, other_user_headers, public_pub):  # noqa: F811
    r = client.post(
        f"/api/artifacts/{public_pub['id']}/versions",
        json={"markdown": "# Public v2\n\nnewer text", "base_version": 1},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["number"] == 2

    r2 = client.get(f"/api/artifacts/{public_pub['id']}/content", params={"version": 1}, headers=other_user_headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["version"] == 1
    assert "some body text" in r2.json()["content"]


def test_content_is_404_for_a_non_reader(client: TestClient, other_user_headers, created_pub):  # noqa: F811
    """``created_pub`` (from ``test_artifacts_api``) is owner-only visible —
    same non-leak 404 as ``GET /{id}``."""
    r = client.get(f"/api/artifacts/{created_pub['id']}/content", headers=other_user_headers)
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "artifact_not_found"


def test_source_is_403_for_a_reader(client: TestClient, other_user_headers, public_pub):  # noqa: F811
    r = client.get(
        f"/api/artifacts/{public_pub['id']}/content",
        params={"representation": "source"},
        headers=other_user_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["error"] == "insufficient_level"


def test_data_query_as_caller_viewer_mode(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    fake_live = _FakeLive({"columns": ["a"], "rows": [[1]], "row_count": 1, "truncated": False, "refreshed_at": None})
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: fake_live)

    r = client.get(f"/api/artifacts/{public_pub['id']}/data/some_query", headers=other_user_headers)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "some_query"
    assert body["mode"] == "viewer"
    assert body["row_count"] == 1
    assert fake_live.calls == [{"name": "some_query", "viewer_id": "viewer1"}]


def test_data_query_refuses_held_version(
    client: TestClient,  # noqa: F811
    monkeypatch,
    fake_repo,  # noqa: F811
    other_user_headers,  # noqa: F811
    public_pub,
):
    fake_repo._pubs[public_pub["id"]]["data_mode"] = "viewer"
    # ``read_query`` builds the live-data service unconditionally, before the
    # mode branch even runs (``shared`` needs it too) — a real
    # ``LiveDataService`` needs a Postgres-backed repo, so this is faked the
    # same as in the success test even though this test never reaches it.
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _FakeLive(None))
    monkeypatch.setattr(
        "src.artifacts.code_review.viewer_hold",
        lambda *a, **k: {"state": "pending", "error": "code_review_pending", "message": "held pending review"},
    )

    r = client.get(f"/api/artifacts/{public_pub['id']}/data/some_query", headers=other_user_headers)

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "code_review_pending"


def test_new_routes_have_audit_posture():
    from src.audit_posture import READ_POSTURE

    assert READ_POSTURE["GET /api/artifacts/{artifact_id}/content"] == "artifact.read"
    assert READ_POSTURE["GET /api/artifacts/{artifact_id}/data/{name}"] == "artifact.read"
