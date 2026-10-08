from __future__ import annotations

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "team@example.com")
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    return client, admin_token


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _google_groups(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == "google_sync"
    }


ADMIN_ID = "admin1"


def test_account_without_google_origin_is_refused(env):
    client, admin_token = env
    resp = client.post("/auth/refresh-groups", headers=_h(admin_token))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["error"] == "not_google_account"
    assert _google_groups(ADMIN_ID) == set()


def test_account_with_google_origin_is_refreshed(env):
    from src.repositories import google_group_sync_state_repo

    client, admin_token = env
    google_group_sync_state_repo().mark_google_sign_in(ADMIN_ID)
    resp = client.post("/auth/refresh-groups", headers=_h(admin_token))
    assert resp.status_code == 200, resp.text
    assert _google_groups(ADMIN_ID) == {"team@example.com"}
