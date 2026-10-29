"""GET /memory/d/<slug> — per-domain drill-down (Task 8.5 of v49 plan)."""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_domain(slug: str, name: str) -> str:
    from src.db import get_system_db
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = get_system_db()
    try:
        return MemoryDomainsRepository(conn).create(
            slug=slug,
            name=name,
            description=f"{name} desc",
            icon="🎯",
            color="#dcfce7",
            created_by="test",
        )
    finally:
        conn.close()


class TestMemoryDomainDetail:
    def test_unknown_slug_returns_404(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/memory/d/does-not-exist", headers=_auth(token))
        assert resp.status_code == 404

    def test_admin_can_view_any_domain(self, seeded_app):
        _make_domain("ops-admin", "Ops")
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/_legacy/memory/d/ops-admin", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.text
        assert "Ops" in body
        shell = c.get("/memory/d/ops-admin", headers=_auth(token))
        assert shell.status_code == 200
        assert 'id="agnes-spa"' in shell.text

    def test_back_link_returns_to_the_library_when_opened_from_it(self, seeded_app, monkeypatch):
        # Library rows link in with ?source=library — sending the visitor
        # "back" to the memory listing would strand them on a page they never
        # opened, so the hero returns to the surface they came from. The
        # library-aware back link lives in the REDESIGNED detail hero — a
        # default instance serves the frozen pre-redesign page instead
        # (tests/test_ui_layout_theme.py::TestDetailPageParity).
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        _make_domain("ops-from-lib", "Ops From Library")
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/_legacy/memory/d/ops-from-lib?source=library", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.text
        # Assert on the hero's own back link — the topnav also carries a
        # /corporate-memory entry, so a bare substring check would pass either
        # way.
        assert 'class="detail-back" href="/library"' in body
        assert "Back to library" in body
        assert 'class="detail-back" href="/corporate-memory"' not in body
        assert "All memory domains" not in body

    def test_analyst_no_grant_blocked(self, seeded_app):
        _make_domain("locked-dom", "Locked")
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/memory/d/locked-dom", headers=_auth(token))
        assert resp.status_code == 403
