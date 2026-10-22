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


def test_only_the_system_group_makes_a_super_admin(_env, super_admin_on):
    from app.auth.super_admin import is_super_admin
    from src.db import SYSTEM_SUPER_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    super_admin_on(["root@example.com"])
    users_repo().create(id="member1", email="member@example.com", name="Member")
    repo = user_groups_repo()
    squatter = repo.create(name=SYSTEM_SUPER_ADMIN_GROUP, description="made by an admin", created_by="admin1")
    user_group_members_repo().add_member(user_id="member1", group_id=squatter["id"], source="admin", added_by="admin1")
    assert is_super_admin("member1") is False

    user_group_members_repo().remove_member("member1", squatter["id"])
    repo.delete(squatter["id"])
    seeded = repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
    user_group_members_repo().add_member(user_id="member1", group_id=seeded["id"], source="admin", added_by="root1")
    assert is_super_admin("member1") is True

    users_repo().create(id="synced1", email="synced@example.com", name="Synced")
    user_group_members_repo().add_member(
        user_id="synced1", group_id=seeded["id"], source="google_sync", added_by="system:google-sync"
    )
    assert is_super_admin("synced1") is False
