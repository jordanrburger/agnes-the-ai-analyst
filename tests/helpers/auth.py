"""v12 admin auth helper for tests.

In v12 the legacy ``users.role`` column is just a NULL artifact. Admin
status is determined by membership in the ``Admin`` system user_group via
``user_group_members``. Tests that create users with ``role='admin'``
through ``UserRepository.create`` must additionally place them into the
Admin group for ``require_admin`` (and the dataset bypass) to pass.

Use :func:`grant_admin` right after creating an admin user in your fixture.
"""

from __future__ import annotations

_LINK_PAGE_CSRF = "test-link-page-csrf-0123456789abcdef"
LINK_PAGE_CSRF_HEADERS = {"Cookie": f"web_csrf={_LINK_PAGE_CSRF}", "X-CSRF-Token": _LINK_PAGE_CSRF}


def grant_admin(conn, user_id: str) -> None:
    """Mark ``user_id`` as admin by inserting a ``user_group_members`` row
    pointing at the seeded Admin system group.

    Idempotent: ``UserGroupMembersRepository.add_member`` upserts.
    """
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories.user_group_members import UserGroupMembersRepository

    row = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()
    if not row:
        raise RuntimeError(f"Admin system group {SYSTEM_ADMIN_GROUP!r} not seeded — DB schema may be uninitialised.")
    UserGroupMembersRepository(conn).add_member(
        user_id,
        row[0],
        source="system_seed",
    )


def mint_mcp_oauth_token(user_id: str, email: str, **extra_claims) -> str:
    import time

    from app.auth.jwt import create_access_token
    from src.repositories import oauth_clients_repo

    token = create_access_token(
        user_id=user_id, email=email, typ="session", extra_claims={"scope": "mcp-oauth", **extra_claims}
    )
    oauth_clients_repo().save_access_token(
        token=token,
        client_id="test-connector",
        scopes=[],
        expires_at=int(time.time()) + 3600,
        subject=user_id,
        resource=None,
    )
    return token
