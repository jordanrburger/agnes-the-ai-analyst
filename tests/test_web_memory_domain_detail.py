"""GET /memory/d/<slug> — per-domain drill-down (Task 8.5 of v49 plan)."""

from __future__ import annotations

from tests._page_refusal import refused_with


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
        assert refused_with(c, "/memory/d/does-not-exist", headers=_auth(token)) == 404

    def test_admin_can_view_any_domain(self, seeded_app):
        _make_domain("ops-admin", "Ops")
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        shell = c.get("/memory/d/ops-admin", headers=_auth(token))
        assert shell.status_code == 200
        assert 'id="agnes-spa"' in shell.text

    def test_analyst_no_grant_blocked(self, seeded_app):
        _make_domain("locked-dom", "Locked")
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        assert refused_with(c, "/memory/d/locked-dom", headers=_auth(token)) == 403
