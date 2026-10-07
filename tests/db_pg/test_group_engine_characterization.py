from __future__ import annotations

import pytest
import sqlalchemy as sa


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")
    monkeypatch.delenv("AGNES_GOOGLE_GROUP_PREFIX", raising=False)
    monkeypatch.delenv("AGNES_GROUP_ADMIN_EMAIL", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    import app.auth.access as access_mod
    from app.auth import group_resync

    group_resync._reset_for_tests()
    access_mod._google_resync_last.clear()
    yield pg_engine_with_schema
    db_pg.dispose()


@pytest.fixture
def alice(pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    return {"id": "u-alice", "email": "alice@example.com"}


@pytest.fixture
def google(monkeypatch):
    import app.auth.group_sync as gs

    class _Google:
        def __init__(self) -> None:
            self.groups: list[str] = []
            self.calls = 0

    g = _Google()

    def fetch(email):
        g.calls += 1
        return list(g.groups)

    monkeypatch.setattr(gs, "fetch_user_groups", fetch)
    return g


def _google_groups(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == "google_sync"
    }


def _mark_google(user_id: str) -> None:
    from src.repositories import google_group_sync_state_repo

    google_group_sync_state_repo().mark_google_sign_in(user_id)


def _audit_rows(engine, action: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = :a ORDER BY timestamp"), {"a": action}
        ).fetchall()
    return [r[0] for r in rows]


def test_password_account_is_never_synced_from_google(pg_instance, alice, google):
    from app.auth import group_resync

    google.groups = ["team@example.com"]
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "not_google"
    assert google.calls == 0
    assert _google_groups(alice["id"]) == set()


def test_google_account_is_synced_and_audited(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "applied"
    assert _google_groups(alice["id"]) == {"team@example.com"}
    rows = _audit_rows(pg_instance, "auth.refresh_groups")
    assert rows == [{"trigger": "freshness", "added": ["team@example.com"], "removed": [], "denied": False}]


def test_empty_answer_keeps_memberships(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    google.groups = []
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "soft_failed"
    assert _google_groups(alice["id"]) == {"team@example.com"}


def test_second_call_inside_the_window_calls_nobody(pg_instance, alice, google):
    from app.auth import group_resync

    _mark_google(alice["id"])
    google.groups = ["team@example.com"]
    first = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=900, trigger="freshness")
    second = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=900, trigger="freshness")
    assert (first, second) == ("applied", "fresh")
    assert google.calls == 1
