from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

PREFIX = "grp_acme_"
MEMBER_GROUP = f"{PREFIX}finance@example.com"
OUTSIDER = "outsider@example.com"


@pytest.fixture
def google(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", PREFIX)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    import app.auth.providers.google as g_mod

    monkeypatch.setattr(g_mod, "is_available", lambda: True)

    def set_userinfo(**claims):
        info = {"email": OUTSIDER, "name": "Outsider", "email_verified": True}
        info.update(claims)
        fake = SimpleNamespace(authorize_access_token=AsyncMock(return_value={"userinfo": info}))
        monkeypatch.setattr(g_mod.oauth, "google", fake, raising=False)

    set_userinfo()
    return SimpleNamespace(
        client=TestClient(shared_app, follow_redirects=False),
        mp=monkeypatch,
        g_mod=g_mod,
        set_userinfo=set_userinfo,
    )


@pytest.fixture
def microsoft(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    monkeypatch.setenv("AGNES_MICROSOFT_GROUP_SYNC_ENABLED", "true")
    monkeypatch.setenv("AGNES_MICROSOFT_GROUP_PREFIX", "agnes-")

    import app.auth.providers.microsoft as ms_mod

    monkeypatch.setattr(ms_mod, "is_available", lambda: True)
    fake = SimpleNamespace(
        authorize_access_token=AsyncMock(
            return_value={"access_token": "graph-token", "userinfo": {"email": OUTSIDER, "name": "Outsider"}}
        )
    )
    monkeypatch.setattr(ms_mod.oauth, "microsoft", fake, raising=False)
    return SimpleNamespace(client=TestClient(shared_app, follow_redirects=False), mp=monkeypatch)


def _google_fetch(mp, fn):
    import app.auth.group_sync as gs_mod

    mp.setattr(gs_mod, "fetch_user_groups", fn)


def _graph_fetch(mp, fn):
    import app.auth.microsoft_group_sync as mgs

    mp.setattr(mgs, "fetch_user_groups", fn)


def _unavailable(*_):
    from app.auth.group_sync import GroupFetchUnavailable

    raise GroupFetchUnavailable("admin sdk 503")


def _user(email):
    from src.repositories import users_repo

    return users_repo().get_by_email(email)


def _signed_in(resp):
    return "access_token=" in resp.headers.get("set-cookie", "")


def _google_callback(env):
    return env.client.get("/auth/google/callback?code=x&state=y")


def _microsoft_callback(env):
    return env.client.get("/auth/microsoft/callback?code=x&state=y")


class TestGoogleGroupGate:
    def test_empty_group_list_is_refused_without_an_account(self, google):
        _google_fetch(google.mp, lambda email: [])
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=not_in_allowed_group"
        assert not _signed_in(resp)
        assert _user(OUTSIDER) is None

    def test_admin_sdk_error_is_refused_without_an_account(self, google):
        _google_fetch(google.mp, _unavailable)
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=group_check_unavailable"
        assert not _signed_in(resp)
        assert _user(OUTSIDER) is None

    def test_missing_dwd_subject_is_refused(self, google):
        google.mp.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=group_check_unavailable"
        assert not _signed_in(resp)

    def test_non_matching_groups_are_refused_without_an_account(self, google):
        _google_fetch(google.mp, lambda email: ["drinks@example.com"])
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=not_in_allowed_group"
        assert _user(OUTSIDER) is None

    def test_confirmed_member_signs_in_during_an_outage(self, google):
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        assert _signed_in(_google_callback(google))

        _google_fetch(google.mp, _unavailable)
        assert _signed_in(_google_callback(google))

    def test_snapshot_from_an_old_prefix_is_refused_during_an_outage(self, google):
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        assert _signed_in(_google_callback(google))

        google.mp.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp_other_")
        _google_fetch(google.mp, _unavailable)
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=group_check_unavailable"
        assert not _signed_in(resp)

    def test_member_whose_groups_are_gone_is_refused(self, google):
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        assert _signed_in(_google_callback(google))

        _google_fetch(google.mp, lambda email: [])
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=not_in_allowed_group"
        assert not _signed_in(resp)

    def test_existing_account_without_a_synced_group_is_refused_during_an_outage(self, google):
        from app.auth.provisioning import ensure_user

        ensure_user(OUTSIDER, "Outsider", source="test")
        _google_fetch(google.mp, _unavailable)
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=group_check_unavailable"
        assert not _signed_in(resp)


class TestGoogleIdentityClaims:
    def test_unverified_email_is_refused(self, google):
        google.set_userinfo(email_verified=False)
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=google_email_unverified"
        assert not _signed_in(resp)

    def test_missing_hd_on_an_allowed_domain_is_refused(self, google):
        google.mp.setattr(google.g_mod, "get_allowed_domains", lambda: ["example.com"])
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        resp = _google_callback(google)
        assert resp.headers["location"] == "/login?error=domain_not_allowed"
        assert not _signed_in(resp)

    def test_workspace_account_on_an_allowed_domain_signs_in(self, google):
        google.mp.setattr(google.g_mod, "get_allowed_domains", lambda: ["example.com"])
        google.set_userinfo(hd="example.com")
        _google_fetch(google.mp, lambda email: [MEMBER_GROUP])
        assert _signed_in(_google_callback(google))


class TestMicrosoftGroupGate:
    def test_empty_group_list_is_refused_without_an_account(self, microsoft):
        _graph_fetch(microsoft.mp, lambda token: [])
        resp = _microsoft_callback(microsoft)
        assert resp.headers["location"] == "/login?error=microsoft_not_in_allowed_group"
        assert _user(OUTSIDER) is None

    def test_graph_error_is_refused_without_an_account(self, microsoft):
        _graph_fetch(microsoft.mp, _unavailable)
        resp = _microsoft_callback(microsoft)
        assert resp.headers["location"] == "/login?error=microsoft_group_check_unavailable"
        assert _user(OUTSIDER) is None

    def test_graph_error_refuses_a_synced_member_too(self, microsoft):
        _graph_fetch(microsoft.mp, lambda token: [{"id": "g1", "mail": "agnes-fin@example.com", "displayName": ""}])
        assert _signed_in(_microsoft_callback(microsoft))

        _graph_fetch(microsoft.mp, _unavailable)
        resp = _microsoft_callback(microsoft)
        assert resp.headers["location"] == "/login?error=microsoft_group_check_unavailable"
        assert not _signed_in(resp)


class TestMagicLinkProvisioning:
    def test_no_new_account_while_a_group_gate_is_configured(self, google):
        import app.auth.providers.email as email_mod

        google.mp.setattr(email_mod, "get_allowed_domains", lambda: ["example.com"])
        assert email_mod._provision_if_allowed("newcomer@example.com") is None
        assert _user("newcomer@example.com") is None

    def test_new_account_without_a_group_gate(self, google):
        import app.auth.providers.email as email_mod

        google.mp.delenv("AGNES_GOOGLE_GROUP_PREFIX")
        google.mp.setattr(email_mod, "get_allowed_domains", lambda: ["example.com"])
        assert email_mod._provision_if_allowed("newcomer@example.com") is not None
