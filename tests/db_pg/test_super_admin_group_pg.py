from __future__ import annotations

import logging

import pytest


@pytest.fixture
def _env(state_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)
    if state_backend == "duckdb":
        from src.db import close_system_db, get_system_db

        close_system_db()
        get_system_db()
    return state_backend


def test_ensure_system_strict_never_promotes(_env, caplog):
    from src.db import SYSTEM_SUPER_ADMIN_GROUP
    from src.repositories import user_groups_repo

    repo = user_groups_repo()
    squatter = repo.create(name=SYSTEM_SUPER_ADMIN_GROUP, description="made by an admin", created_by="admin1")

    with caplog.at_level(logging.ERROR):
        assert repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins") is None

    assert not repo.get(squatter["id"])["is_system"]
    assert any(SYSTEM_SUPER_ADMIN_GROUP in record.getMessage() for record in caplog.records)

    repo.delete(squatter["id"])
    seeded = repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
    assert seeded["is_system"]
    assert repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")["id"] == seeded["id"]


def test_only_a_super_admin_written_membership_of_the_system_group_counts(_env, super_admin_on):
    from app.auth.access import is_user_admin
    from app.auth.super_admin import is_super_admin
    from src.db import SYSTEM_SUPER_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    super_admin_on(["root@example.com"])
    members = user_group_members_repo()
    repo = user_groups_repo()
    for user_id in ("squatted1", "prepared1", "synced1", "named1"):
        users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)

    squatter = repo.create(name=SYSTEM_SUPER_ADMIN_GROUP, description="made by an admin", created_by="admin1")
    members.add_member(user_id="squatted1", group_id=squatter["id"], source="super_admin", added_by="admin1")
    assert is_super_admin("squatted1") is False

    members.remove_member("squatted1", squatter["id"])
    repo.delete(squatter["id"])
    seeded = repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
    members.add_member(user_id="prepared1", group_id=seeded["id"], source="admin", added_by="admin1")
    members.add_member(user_id="synced1", group_id=seeded["id"], source="google_sync", added_by="system:google-sync")
    members.add_member(user_id="named1", group_id=seeded["id"], source="super_admin", added_by="root1")

    for user_id in ("prepared1", "synced1"):
        assert is_super_admin(user_id) is False
        assert is_user_admin(user_id) is False
    assert is_super_admin("named1") is True
    assert is_user_admin("named1") is True
