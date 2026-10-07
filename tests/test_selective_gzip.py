"""Behavioral checks of the app's gzip policy through the real middleware stack.

The policy itself (content type, never path) is unit-tested in
``tests/test_gzip_content_type.py``; these drive ``create_app()`` to prove the
routes that used to need a hand-kept skip list come out right by content type.
"""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def isolated_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def test_wheel_download_is_not_gzipped(isolated_client, tmp_path, monkeypatch):
    wheel = tmp_path / "agnes_fake-1.0-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04" + b"x" * 4096)
    monkeypatch.setenv("AGNES_CLI_DIST_DIR", str(tmp_path))

    resp = isolated_client.get(f"/cli/wheel/{wheel.name}", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert "gzip" not in resp.headers.get("content-encoding", "")
    assert resp.content.startswith(b"PK")


def test_install_page_is_gzipped(isolated_client):
    resp = isolated_client.get("/setup", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"


def test_no_accept_encoding_means_no_gzip_anywhere(isolated_client):
    resp = isolated_client.get("/setup", headers={"Accept-Encoding": "identity"})
    assert resp.status_code == 200
    assert "gzip" not in resp.headers.get("content-encoding", "")


def test_the_app_compresses_by_content_type_not_by_path(shared_app):
    from app.middleware.gzip import ContentTypeGZipMiddleware

    installed = [m for m in shared_app.user_middleware if m.cls is ContentTypeGZipMiddleware]
    assert len(installed) == 1
    assert installed[0].kwargs == {"minimum_size": 1024}
