from __future__ import annotations

import pytest
from googleapiclient.errors import HttpError


class _Resp(dict):
    def __init__(self, status):
        super().__init__()
        self.status = status
        self.reason = "x"


class _GoneService:
    def groups(self):
        return self

    def list(self, **_):
        return self

    def execute(self):
        raise HttpError(_Resp(404), b"{}")


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SUBJECT", "admin@example.com")
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SA_EMAIL", "agnes@project.iam.gserviceaccount.com")
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    from src.db import close_system_db

    close_system_db()
    import app.auth.group_sync as gs

    monkeypatch.setattr(gs, "build_directory_service", lambda subject, sa, key: _GoneService())
    yield monkeypatch
    close_system_db()


def _seed():
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="gone1", email="gone@example.com", name="Gone")
    group = user_groups_repo().ensure("analysts@example.com")
    user_group_members_repo().replace_google_sync_groups("gone1", [group["id"]], added_by="system:google-sync")


def _google_rows():
    from src.repositories import user_group_members_repo

    return [
        r for r in user_group_members_repo().list_groups_with_meta_for_user("gone1") if r["source"] == "google_sync"
    ]


def test_a_404_clears_the_groups_when_the_switch_is_on(env):
    from app import switches

    original = switches.switch_value
    env.setattr(switches, "switch_value", lambda n: True if n == "google_group_source" else original(n))
    _seed()
    from app.auth.group_sync import apply_user_groups

    result = apply_user_groups("gone1", "gone@example.com", None)
    assert result.user_gone and result.applied and not result.soft_failed
    assert _google_rows() == []


def test_a_404_stays_a_soft_fail_when_the_switch_is_off(env):
    _seed()
    from app.auth.group_sync import apply_user_groups

    result = apply_user_groups("gone1", "gone@example.com", None)
    assert result.soft_failed and not result.user_gone
    assert len(_google_rows()) == 1
