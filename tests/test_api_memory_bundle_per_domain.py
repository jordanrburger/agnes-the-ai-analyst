"""Tests for ``GET /api/memory/bundle?domain=<slug>`` (Task 7.5).

The per-domain variant returns ``text/markdown`` and is RBAC-gated on
``MEMORY_DOMAIN`` grants (admins bypass via ``can_access``). It's what
``agnes pull`` writes to ``~/.claude/memory/<slug>/bundle.md``.
"""

from __future__ import annotations

from src.db import get_system_db
from src.repositories.memory_domains import MemoryDomainsRepository
from src.repositories.resource_grants import ResourceGrantsRepository
from src.repositories.user_group_members import UserGroupMembersRepository


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create_domain(slug: str, name: str = "T") -> str:
    conn = get_system_db()
    repo = MemoryDomainsRepository(conn)
    try:
        existing = repo.get_by_slug(slug)
        if existing:
            return existing["id"]
        domain_id = repo.create(
            name=name,
            slug=slug,
            description="Test domain",
            icon=None,
            color=None,
            created_by="test",
        )
    finally:
        conn.close()
    return domain_id


def _grant_user_group_access_to_domain(domain_id: str, group_name: str = "Everyone", *, user_id: str = "analyst1"):
    conn = get_system_db()
    try:
        gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [group_name]).fetchone()[0]
        ResourceGrantsRepository(conn).create(
            group_id=gid,
            resource_type="memory_domain",
            resource_id=domain_id,
            assigned_by="test",
        )
        # The seeded_app fixture creates users AFTER the schema migration's
        # Everyone backfill, so they aren't members of any group yet. Add
        # them explicitly so the grant resolves through the user.
        UserGroupMembersRepository(conn).add_member(
            user_id,
            gid,
            source="test",
        )
    finally:
        conn.close()


class TestPerDomainBundle:
    def test_admin_can_fetch_any_domain(self, seeded_app):
        c = seeded_app["client"]
        _create_domain("phase7-admin", "Admin Domain")

        resp = c.get(
            "/api/memory/bundle?domain=phase7-admin",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/markdown")
        assert "Admin Domain" in resp.text

    def test_user_with_grant_can_fetch(self, seeded_app):
        c = seeded_app["client"]
        dom_id = _create_domain("phase7-granted", "Granted Domain")
        _grant_user_group_access_to_domain(dom_id, "Everyone")

        resp = c.get(
            "/api/memory/bundle?domain=phase7-granted",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        assert "Granted Domain" in resp.text

    def test_user_without_grant_gets_403(self, seeded_app):
        c = seeded_app["client"]
        _create_domain("phase7-private", "Private Domain")

        # Make sure analyst is not in any admin group AND no resource_grants
        # row exists on this domain → can_access returns False.
        # Remove analyst from any non-Everyone groups (none should exist
        # initially, but be defensive).
        resp = c.get(
            "/api/memory/bundle?domain=phase7-private",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_unknown_slug_404(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get(
            "/api/memory/bundle?domain=does-not-exist",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404

    def test_empty_domain_renders_placeholder(self, seeded_app):
        c = seeded_app["client"]
        _create_domain("phase7-empty", "Empty Domain")
        resp = c.get(
            "/api/memory/bundle?domain=phase7-empty",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert "_No items" in resp.text

    def test_legacy_no_domain_param_still_returns_json(self, seeded_app):
        """Backward-compat: bare /api/memory/bundle still returns JSON."""
        c = seeded_app["client"]
        resp = c.get(
            "/api/memory/bundle",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        # No domain → original JSON shape.
        data = resp.json()
        assert "mandatory" in data
        assert "approved" in data
        assert "token_budget" in data
