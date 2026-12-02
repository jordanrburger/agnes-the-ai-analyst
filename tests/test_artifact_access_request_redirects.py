from __future__ import annotations

from fastapi.testclient import TestClient

from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE
from src.artifacts.secrets import nonce_hash
from tests.test_artifacts_handoff import (
    HOST,
    MAIN_URL,
    SHARE,
    _browser,
    _path_of,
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

PAGE = f"/artifacts-access?share={SHARE}"


def _reader_session(hosts) -> TestClient:
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    nonce = reader.cookies[f"__Host-{HANDOFF_NONCE_COOKIE.removeprefix('__Host-')}"]
    minted = signed_in.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(nonce)}",
        follow_redirects=False,
    )
    reader.get(_path_of(minted.headers["location"]), follow_redirects=False)
    assert reader.get(f"/p/{SHARE}").status_code == 200
    return reader


def test_handoff_no_access_redirects_to_request_page(hosts):
    _revoke()
    response = hosts["signed_in"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == PAGE


def test_existing_reader_gets_artifact_not_request_page(hosts):
    response = hosts["signed_in"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(f"https://{HOST}/_handoff?c=")


def test_rotated_link_keeps_404(hosts):
    _revoke()
    response = hosts["signed_in"].get("/artifacts/handoff?share=rotated-away&n=abc", follow_redirects=False)
    assert response.status_code == 404


def test_trashed_keeps_404(hosts, reader_state):
    _revoke()
    reader_state["artifact"]["status"] = "trashed"
    response = hosts["signed_in"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 404


def test_anonymous_redirects_to_login(hosts):
    response = hosts["main"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login?next=")


def test_disabled_feature_keeps_404(hosts, artifacts_on):
    _revoke()
    artifacts_on["enabled"] = False
    response = hosts["signed_in"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 404


def test_view_as_keeps_404(hosts, monkeypatch):
    _revoke()
    monkeypatch.setattr("src.artifacts.access_requests._view_as_active", lambda user: True)
    response = hosts["signed_in"].get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 404


def test_reader_host_document_routes_redirect(hosts):
    reader = _reader_session(hosts)
    _revoke()
    for path in (
        f"/p/{SHARE}",
        f"/p/{SHARE}/review",
        f"/p/{SHARE}/pages/research",
        f"/p/{SHARE}/pages/research/v/1",
        f"/p/{SHARE}/v/1",
        f"/p/{SHARE}/versions",
    ):
        response = reader.get(path, headers=_browser(), follow_redirects=False)
        assert response.status_code == 302, path
        assert response.headers["location"] == f"{MAIN_URL}{PAGE}"


def test_reader_host_other_routes_keep_404(hosts):
    reader = _reader_session(hosts)
    _revoke()
    for suffix in (
        "/raw",
        "/meta",
        "/export/markdown",
        "/source",
        "/pages/research/raw",
        "/pages/research/v/1/raw",
        "/pages/research/export/markdown",
    ):
        path = f"/p/{SHARE}{suffix}"
        response = reader.get(path, headers=_browser(), follow_redirects=False)
        assert response.status_code == 404, path


def test_reader_host_post_keeps_404(hosts):
    reader = _reader_session(hosts)
    _revoke()
    response = reader.post(f"/p/{SHARE}/review", headers=_browser(), follow_redirects=False)
    assert response.status_code in (404, 405)


def test_reader_host_disabled_feature_keeps_404(hosts, artifacts_on):
    reader = _reader_session(hosts)
    _revoke()
    artifacts_on["enabled"] = False
    response = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert response.status_code == 404


def test_reader_host_trashed_keeps_404(hosts, reader_state):
    reader = _reader_session(hosts)
    _revoke()
    reader_state["artifact"]["status"] = "trashed"
    response = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert response.status_code == 404


def test_access_page_sends_an_anonymous_visitor_to_login(hosts):
    response = hosts["main"].get(PAGE, headers=_browser(), follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/login?next=%2Fartifacts-access%3Fshare%3D{SHARE}"


def test_access_page_serves_the_shell_to_a_signed_in_person(hosts):
    response = hosts["signed_in"].get(PAGE, headers=_browser(), follow_redirects=False)
    assert response.status_code == 200
    assert "agnes-spa" in response.text


def test_access_page_sends_no_referrer_and_is_not_cached(hosts):
    response = hosts["signed_in"].get(PAGE, headers=_browser(), follow_redirects=False)
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
