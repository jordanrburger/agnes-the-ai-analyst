"""Pre-auth privacy link (#2408: /privacy was an orphan route — nothing in the
UI, authed or not, linked to it).

`_footer.html` covers every authenticated chrome (see test_web_footer.py's
`TestPrivacyLink`); this covers the one surface that has no footer at all —
`base_login.html`, shared by /login and friends — and pins that /privacy
itself never links a popup of itself over itself.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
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


def test_login_page_links_privacy(web_client, monkeypatch):
    monkeypatch.delenv("AGNES_PRIVACY_POLICY_URL", raising=False)
    resp = web_client.get("/login")
    assert resp.status_code == 200
    assert 'href="/privacy"' in resp.text
    assert 'data-open-modal="privacy-modal"' in resp.text
    assert 'id="privacy-modal"' in resp.text


def test_login_page_respects_operator_policy_url(web_client, monkeypatch):
    monkeypatch.setenv("AGNES_PRIVACY_POLICY_URL", "https://acme.example/privacy")
    resp = web_client.get("/login")
    assert resp.status_code == 200
    assert 'href="https://acme.example/privacy"' in resp.text
    assert 'target="_blank" rel="noopener"' in resp.text
    assert 'id="privacy-modal"' not in resp.text


def test_privacy_page_does_not_link_a_modal_of_itself(web_client, monkeypatch):
    monkeypatch.delenv("AGNES_PRIVACY_POLICY_URL", raising=False)
    resp = web_client.get("/privacy")
    assert resp.status_code == 200
    assert "pre-auth-privacy-link" not in resp.text
    assert 'data-open-modal="privacy-modal"' not in resp.text
