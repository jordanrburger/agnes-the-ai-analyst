"""Regression test: ``seed_admin`` adds the user to BOTH Admin AND
Everyone groups.

When LOCAL_DEV_MODE is on (or ``SEED_ADMIN_EMAIL`` is set in
production), ``app/main.py`` seeds an admin user on startup. Previously
it only added them to ``Admin``, so Everyone-scoped grants — the
canonical pattern for "every-user-sees-this" required onboarding —
didn't surface on the seed admin's own /catalog. Looked like a bug.

This regression locks in the dual-group seeding so a fresh
LOCAL_DEV_MODE checkout can demonstrate Required-tier grants without a
manual ``/admin/access`` Everyone-membership step first.
"""

from __future__ import annotations

import logging

import pytest

from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP


@pytest.fixture
def boot_env(tmp_path, monkeypatch):
    from src.db import close_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-minimum-32-chars!!")
    monkeypatch.delenv("SEED_ADMIN_PASSWORD", raising=False)
    close_system_db()
    yield monkeypatch
    close_system_db()


def _boot(monkeypatch, seed_email: str) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from src.db import close_system_db

    monkeypatch.setenv("SEED_ADMIN_EMAIL", seed_email)
    with TestClient(app):
        pass
    close_system_db()


def _users_matching(email: str) -> list[tuple[str, str]]:
    from src.db import get_system_db

    return get_system_db().execute("SELECT id, email FROM users WHERE lower(email) = lower(?)", [email]).fetchall()


def _membership_counts(user_id: str) -> dict[str, int]:
    from src.db import get_system_db

    rows = (
        get_system_db()
        .execute(
            "SELECT g.name, COUNT(*) FROM user_group_members m JOIN user_groups g ON g.id = m.group_id "
            "WHERE m.user_id = ? GROUP BY g.name",
            [user_id],
        )
        .fetchall()
    )
    return {name: count for name, count in rows}


def test_seed_admin_lands_in_both_admin_and_everyone(boot_env):
    _boot(boot_env, "Dev@Example.com")

    users = _users_matching("dev@example.com")
    assert [email for _, email in users] == ["dev@example.com"]
    counts = _membership_counts(users[0][0])
    assert counts.get(SYSTEM_ADMIN_GROUP) == 1
    assert counts.get(SYSTEM_EVERYONE_GROUP) == 1


def test_seed_admin_is_idempotent_on_re_run(boot_env):
    _boot(boot_env, "dev@example.com")
    _boot(boot_env, "dev@example.com")

    users = _users_matching("dev@example.com")
    assert len(users) == 1
    counts = _membership_counts(users[0][0])
    assert counts.get(SYSTEM_ADMIN_GROUP) == 1
    assert counts.get(SYSTEM_EVERYONE_GROUP) == 1


def test_seed_admin_block_resolves_identity_case_insensitively(boot_env):
    from src.repositories import users_repo

    users_repo().create(id="legacy-admin", email="Dev@Example.com", name="Dev", password_hash=None)

    _boot(boot_env, "DEV@EXAMPLE.COM")

    assert [user_id for user_id, _ in _users_matching("dev@example.com")] == ["legacy-admin"]
    counts = _membership_counts("legacy-admin")
    assert counts.get(SYSTEM_ADMIN_GROUP) == 1
    assert counts.get(SYSTEM_EVERYONE_GROUP) == 1


def test_seed_admin_failure_is_logged_and_recorded_durably(boot_env):
    import app.main as app_main
    from src.db import get_system_db

    real_members_repo = app_main.user_group_members_repo

    class _AddMemberFails:
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        def add_member(self, **kwargs):
            raise RuntimeError("boom")

    boot_env.setattr(app_main, "user_group_members_repo", lambda: _AddMemberFails(real_members_repo()))

    records: list[logging.LogRecord] = []

    class _Handler(logging.Handler):
        def emit(self, record):
            records.append(record)

    logger = logging.getLogger("app.main")
    handler = _Handler(level=logging.ERROR)
    logger.addHandler(handler)
    try:
        _boot(boot_env, "dev@example.com")
    finally:
        logger.removeHandler(handler)

    seed_errors = [r for r in records if r.getMessage().startswith("Seed admin failed for dev@example.com")]
    assert len(seed_errors) == 1
    assert seed_errors[0].exc_info is not None

    rows = (
        get_system_db()
        .execute("SELECT resource, result FROM audit_log WHERE action = 'startup.seed_admin_failed'")
        .fetchall()
    )
    assert rows == [("dev@example.com", "error")]
