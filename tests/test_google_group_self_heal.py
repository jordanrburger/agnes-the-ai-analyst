"""Tests for the Google group self-heal-on-miss feature (#504).

When a PAT caller is denied access to a resource and Google group sync is
configured, ``require_resource_access`` re-fetches Workspace groups for that
user and retries the access check — all without a browser re-login.

Three scenarios:

1. User gains access after re-sync (the primary bug fix).
2. Cooldown prevents a second Admin SDK call within the window.
3. Self-heal is skipped entirely when Google sync is not configured.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()

    app = shared_app
    client = TestClient(app, raise_server_exceptions=True)

    # Reset the in-process cooldown cache so tests don't bleed into each other.
    import app.auth.access as access_mod

    access_mod._google_resync_last.clear()

    yield {"client": client, "monkeypatch": monkeypatch, "tmp_path": tmp_path}
    close_system_db()


def _create_user_and_token(client: TestClient, email: str = "pat@example.com"):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository

    ph = PasswordHasher()
    conn = get_system_db()
    user_id = email.split("@")[0]
    UserRepository(conn).create(
        id=user_id,
        email=email,
        name=user_id,
        password_hash=ph.hash("UserPass1!"),
    )
    conn.close()
    r = client.post("/auth/token", json={"email": email, "password": "UserPass1!"})
    assert r.status_code == 200, r.text
    return user_id, {"Authorization": f"Bearer {r.json()['access_token']}"}


def _grant_group_to_plugin(group_name: str, resource_id: str):
    from app.resource_types import ResourceType
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        group = UserGroupsRepository(conn).ensure(group_name)
        ResourceGrantsRepository(conn).create(
            group_id=group["id"], resource_type=ResourceType.MARKETPLACE_PLUGIN.value, resource_id=resource_id
        )
    finally:
        conn.close()


def _set_fetch(monkeypatch, groups: list[str]) -> None:
    import app.auth.group_sync as gs_mod

    monkeypatch.setattr(gs_mod, "fetch_user_groups", lambda email: list(groups))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_self_heal_grants_access_after_group_added(env):
    client = env["client"]
    monkeypatch = env["monkeypatch"]
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")

    import app.auth.access as access_mod

    _user_id, headers = _create_user_and_token(client)
    _grant_group_to_plugin("analysts@example.com", "acme-mp/acme-plugin")
    url = "/api/marketplace/curated/acme-mp/acme-plugin/install"

    _set_fetch(monkeypatch, [])
    denied = client.delete(url, headers=headers)
    assert denied.status_code == 403, denied.text

    access_mod._google_resync_last.clear()
    _set_fetch(monkeypatch, ["analysts@example.com"])
    healed = client.delete(url, headers=headers)
    assert healed.status_code == 204, healed.text


def test_self_heal_cooldown_prevents_repeated_sdk_calls(env):
    """Within the cooldown window, ``_maybe_resync_google_groups`` must not
    call the Admin SDK a second time.
    """
    monkeypatch = env["monkeypatch"]
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")

    call_count = 0
    import app.auth.group_sync as gs_mod

    def counting_fetch(email):
        nonlocal call_count
        call_count += 1
        return []

    monkeypatch.setattr(gs_mod, "fetch_user_groups", counting_fetch)

    import app.auth.access as access_mod

    access_mod._google_resync_last.clear()

    # First call — should attempt resync (call_count → 1).
    access_mod._maybe_resync_google_groups("user-1", "user-1@example.com")
    assert call_count == 1

    # Second call within cooldown — must be skipped (call_count stays 1).
    access_mod._maybe_resync_google_groups("user-1", "user-1@example.com")
    assert call_count == 1, "Admin SDK called twice within cooldown window"


def test_self_heal_skipped_without_google_config(env, monkeypatch):
    """When neither GOOGLE_ADMIN_SDK_SUBJECT nor GOOGLE_ADMIN_SDK_MOCK_GROUPS
    is set, ``_maybe_resync_google_groups`` returns False immediately.
    """
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    import app.auth.group_sync as gs_mod

    monkeypatch.setattr(
        gs_mod, "fetch_user_groups", lambda e: (_ for _ in ()).throw(AssertionError("should not be called"))
    )

    import app.auth.access as access_mod

    access_mod._google_resync_last.clear()
    result = access_mod._maybe_resync_google_groups("user-x", "user-x@example.com")
    assert result is False, "Expected False when Google sync not configured"
