"""Tests for the /admin/knowledge-digests page (K4, #799).

The server renders the React shell (data + CRUD are fetched client-side against
/api/admin/knowledge-digests), so the assertions here are auth gating, the
feature gate and shell markers, not full CRUD behavior (that's covered by
tests/test_api_knowledge_digests.py).
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def digests_page_on(monkeypatch):
    """The PAGE is hidden by default since the admin cleanup (the API, the CLI
    and the scheduler job are untouched — see get_knowledge_digests_ui_enabled).
    These tests are the page's own auth gating and shell markers, so they
    expose it."""
    monkeypatch.setenv("AGNES_KNOWLEDGE_DIGESTS_ENABLED", "1")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestKnowledgeDigestsPageAuth:
    def test_non_admin_cannot_load_page(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/admin/knowledge-digests", headers=_auth(token))
        assert resp.status_code == 403

    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin/knowledge-digests", follow_redirects=False)
        assert resp.status_code in (302, 303, 307)

    def test_page_is_hidden_when_the_feature_is_off(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_KNOWLEDGE_DIGESTS_ENABLED", "0")
        resp = seeded_app["client"].get(
            "/admin/knowledge-digests", headers=_auth(seeded_app["admin_token"]), follow_redirects=False
        )
        assert resp.status_code == 302
        assert resp.headers["location"] == "/"


class TestKnowledgeDigestsNav:
    def test_nav_link_absent_for_non_admin(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/skills", headers=_auth(token))
        assert resp.status_code == 200
        rail = resp.text.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
        assert "/admin/knowledge-digests" not in rail
