"""Curated Memory is reachable by every authenticated user, not just admins.

Originally (v49 Task 8.11) that meant a ``/corporate-memory`` link in the
topnav's primary nav, next to "Data Packages". Two things have moved since:
the topnav chrome was retired in Wave 0 (2026-08), and Memory folded into the
Library — ``/corporate-memory`` 302s to the Library's Memory band rather than
carrying a rail row of its own.

What the suite still pins is the part that was the point: a non-admin has a
route to curated memory from ordinary chrome, and the admin moderation queue
at ``/admin/corporate-memory`` stays a DISTINCT surface in the admin
inventory — one is not a substitute for the other.
"""

from __future__ import annotations

import uuid


def _make_domain(slug: str, name: str) -> str:
    from src.repositories import memory_domains_repo

    return memory_domains_repo().create(
        slug=slug, name=name, description=f"{name} desc", icon=None, color=None, created_by="test"
    )


def _grant(group_name: str, resource_id: str, requirement: str, users: list[str]) -> None:
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        group_id = conn.execute("SELECT id FROM user_groups WHERE name = ?", [group_name]).fetchone()[0]
        for user in users:
            UserGroupMembersRepository(conn).add_member(user, group_id, source="test")
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'memory_domain', ?, ?, CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), group_id, resource_id, requirement],
        )
    finally:
        conn.close()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_non_admin_reaches_granted_curated_memory(seeded_app):
    """A non-admin actually gets to the curated memory they were granted.

    The door is the Library, which absorbed the Memory browse — /corporate-memory
    302s into its Memory band. Both halves are asserted: that the redirect is a
    redirect and not an admin gate, and that the granted domain is really on the
    page it lands on.

    An earlier revision of this test asserted `href="/library"` in the body and
    `href="/admin"` absent. Both were true of every authed page and neither
    mentioned memory, so it could not fail for the reason the file exists.
    """
    dom = _make_domain(slug="nav-mem", name="Nav Memory")
    _grant("Everyone", dom, requirement="required", users=["analyst1"])

    c = seeded_app["client"]
    token = seeded_app["analyst_token"]

    hop = c.get("/corporate-memory", headers=_auth(token), follow_redirects=False)
    assert hop.status_code == 302, f"non-admin got {hop.status_code}, not a redirect into the Library"
    assert hop.headers["location"] == "/library?section=memory_domain"

    landing = c.get(hop.headers["location"], headers=_auth(token))
    assert landing.status_code == 200
    assert "Nav Memory" in landing.text, "the granted domain is not on the page the redirect lands on"
