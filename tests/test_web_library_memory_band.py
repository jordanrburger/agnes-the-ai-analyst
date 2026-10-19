"""tests/test_web_library_memory_band.py — the Library Memory band's
empty-domain hiding.
"""

from __future__ import annotations

import uuid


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


def _grant_domain(group_name: str, domain_id: str, requirement: str = "available", users: list[str] | None = None):
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        gid_row = conn.execute("SELECT id FROM user_groups WHERE name = ?", [group_name]).fetchone()
        if not gid_row:
            return
        group_id = gid_row[0]
        # seeded_app creates users via the repo, which does NOT auto-join
        # Everyone (that happens at login) — memberships must be explicit.
        for u in users or []:
            try:
                UserGroupMembersRepository(conn).add_member(u, group_id, source="test")
            except Exception:
                pass
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'memory_domain', ?, ?, CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), group_id, domain_id, requirement],
        )
    finally:
        conn.close()


def test_empty_optional_domain_hidden(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    empty = _make_domain("lib-empty", "Lib Empty")
    _grant_domain("Everyone", empty, users=["analyst1"])
    c = seeded_app["client"]
    resp = c.get("/_legacy/library", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert "Lib Empty" not in resp.text


def test_empty_required_domain_stays_visible(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    dom = _make_domain("lib-empty-req", "Lib Empty Required")
    _grant_domain("Everyone", dom, requirement="required", users=["analyst1"])
    c = seeded_app["client"]
    resp = c.get("/_legacy/library", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert "Lib Empty Required" in resp.text
