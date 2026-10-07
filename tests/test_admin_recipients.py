from __future__ import annotations

import pytest

from app.notifications import admin_recipients


def _add_to_admin(user_id: str, email: str) -> None:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    if users_repo().get_by_id(user_id) is None:
        users_repo().create(id=user_id, email=email, name=user_id)
    group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(user_id, group["id"], source="admin")


@pytest.fixture
def admins(seeded_app):
    return seeded_app


def test_admin_recipients_are_the_people_in_the_admin_group(admins):
    ids = {r["id"] for r in admin_recipients()}
    assert "admin1" in ids
    assert "analyst1" not in ids


def test_admin_recipients_leave_out_agnes_own_system_accounts(admins):
    _add_to_admin("scheduler-sys", "scheduler@system.local")
    ids = {r["id"] for r in admin_recipients()}
    assert "scheduler-sys" not in ids
    assert "admin1" in ids


def test_admin_recipients_leave_out_deactivated_admins(admins):
    from src.repositories import users_repo

    _add_to_admin("gone1", "gone@test.com")
    users_repo().update(id="gone1", active=False)
    assert "gone1" not in {r["id"] for r in admin_recipients()}


def test_admin_recipients_carry_the_email_for_later_channels(admins):
    by_id = {r["id"]: r for r in admin_recipients()}
    assert by_id["admin1"]["email"] == "admin@test.com"


def test_no_admin_group_means_no_recipients(monkeypatch):
    class _NoGroups:
        def get_by_name(self, name):
            return None

    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: _NoGroups())
    assert admin_recipients() == []
