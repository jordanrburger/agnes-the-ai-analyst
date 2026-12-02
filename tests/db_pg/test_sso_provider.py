"""Provider tests for the external SSO login flow (design 2026-08-28).

House pattern: no live-IdP E2E — the authlib client is monkeypatched
(``_oauth_client``) and the binding algorithm is exercised as a function
(``bind_external_identity``). PG-backed via ``build_seeded_client`` (the
repos are PG-only, A3 ratchet).
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi.responses import RedirectResponse

from tests.db_pg._parity_sweep_util import build_seeded_client

TENANT_GUID = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT = "00000000-0000-0000-0000-000000000001"
OKTA_ISSUER = "https://example.okta.com"


@pytest.fixture
def sso_pg(tmp_path, monkeypatch, pg_engine):
    """PG-backed client with an enabled SSO config (secret stored)."""
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())

    from src.repositories import sso_config_repo

    repo = sso_config_repo()
    repo.upsert_config(
        tenant_id=TENANT_GUID,
        client_id="app-client-id",
        display_name="Fabrikam",
        allowed_email_domains=["fabrikam.com"],
        enabled=True,
        updated_by="admin1",
    )
    repo.set_client_secret("s3cret")
    return client, admin_token


@pytest.fixture
def sso_okta_pg(sso_pg):
    from src.repositories import sso_config_repo

    sso_config_repo().upsert_config(
        preset="okta",
        issuer=OKTA_ISSUER,
        client_id="app-client-id",
        display_name="Example Okta",
        allowed_email_domains=["example.com"],
        enabled=True,
        updated_by="admin1",
    )
    return sso_pg


def _okta_userinfo(**overrides):
    info = {
        "iss": OKTA_ISSUER,
        "aud": "app-client-id",
        "sub": "00u1abcDEF",
        "email": "User@Example.com",
        "email_verified": True,
        "name": "Example User",
    }
    info.update(overrides)
    return info


def _userinfo(**overrides):
    info = {
        "email": "user@fabrikam.com",
        "name": "Fabrikam User",
        "oid": "AAAAAAAA-1111-2222-3333-BBBBBBBBBBBB",
        "tid": TENANT_GUID,
    }
    info.update(overrides)
    return info


def _okta_metadata(**overrides):
    doc = {
        "issuer": OKTA_ISSUER,
        "authorization_endpoint": OKTA_ISSUER + "/oauth2/v1/authorize",
        "token_endpoint": OKTA_ISSUER + "/oauth2/v1/token",
        "jwks_uri": OKTA_ISSUER + "/oauth2/v1/keys",
        "userinfo_endpoint": OKTA_ISSUER + "/oauth2/v1/userinfo",
    }
    doc.update(overrides)
    return doc


class _FakeOAuthClient:
    """Stands in for the authlib client: records the authorize kwargs, mints
    a per-flow OAuth state (like the real client), and returns a canned
    token from the callback exchange."""

    def __init__(self, token=None, exchange_error=None, metadata=None, userinfo_response=None):
        self.token = token
        self.exchange_error = exchange_error
        self.metadata = _okta_metadata() if metadata is None else metadata
        self.userinfo_response = userinfo_response
        self.authorize_kwargs: dict = {}
        self.states: list[str] = []
        self.authorize_access_token = AsyncMock(side_effect=self._exchange)
        self.userinfo = AsyncMock(side_effect=self._userinfo)

    async def load_server_metadata(self):
        return self.metadata

    @property
    def last_state(self) -> str:
        return self.states[-1] if self.states else ""

    async def authorize_redirect(self, request, redirect_uri, **kwargs):
        self.authorize_kwargs = {"redirect_uri": redirect_uri, **kwargs}
        state = f"fake-state-{len(self.states) + 1}"
        self.states.append(state)
        return RedirectResponse(f"https://login.microsoftonline.com/fake/authorize?state={state}")

    async def _exchange(self, request):
        if self.exchange_error is not None:
            raise self.exchange_error
        return self.token

    async def _userinfo(self, **kwargs):
        if self.userinfo_response is None:
            raise httpx2.ConnectError("userinfo endpoint unreachable")
        return self.userinfo_response


def _install_fake_client(monkeypatch, **kwargs) -> _FakeOAuthClient:
    from app.auth.providers import sso

    fake = _FakeOAuthClient(**kwargs)
    monkeypatch.setattr(sso, "_oauth_client", lambda: fake)
    return fake


# ---------------------------------------------------------------------------
# binding algorithm (as a function)
# ---------------------------------------------------------------------------


def _bind_full(**overrides):
    from app.auth.providers.sso import bind_external_identity

    kwargs = {
        "provider_type": "entra_oidc",
        "subject": "oid-1",
        "tenant_id": TENANT_GUID.lower(),
        "email": "user@fabrikam.com",
        "name": "Fabrikam User",
    }
    kwargs.update(overrides)
    return bind_external_identity(**kwargs)


def _bind(**overrides):
    return _bind_full(**overrides)[:2]


def _bind_okta(**overrides):
    kwargs = {
        "provider_type": "okta_oidc",
        "subject": "00u1abcDEF",
        "tenant_id": OKTA_ISSUER,
        "email": "user@example.com",
        "name": "Example User",
    }
    kwargs.update(overrides)
    return _bind(**kwargs)


def test_bind_first_login_creates_user_and_links(sso_pg):
    user, error = _bind()
    assert error is None
    assert user["email"] == "user@fabrikam.com"

    from src.repositories import user_external_identities_repo, user_group_members_repo

    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert row is not None
    assert row["subject"] == "oid-1"
    assert row["tenant_id"] == TENANT_GUID.lower()
    assert row["email_at_link"] == "user@fabrikam.com"
    assert row["last_login_at"] is not None
    # JIT user gets Everyone membership only.
    assert user_group_members_repo().list_group_names_for_user(user["id"]) == ["Everyone"]


def test_bind_attaches_to_existing_user_by_email(sso_pg):
    from src.repositories import users_repo

    users_repo().create(id="u-exist", email="user@fabrikam.com", name="Existing")
    user, error = _bind()
    assert error is None
    assert user["id"] == "u-exist"


def test_bind_subject_hit_beats_email(sso_pg):
    """An email change in the customer tenant cannot re-target the login
    onto a different existing Agnes account."""
    from src.repositories import users_repo

    users_repo().create(id="u-victim", email="victim@fabrikam.com", name="Victim")
    user, error = _bind()  # links to a JIT user for user@fabrikam.com
    linked_id = user["id"]

    # Same subject now asserts the VICTIM's email — must stay on linked_id.
    user2, error2 = _bind(email="victim@fabrikam.com")
    assert error2 is None
    assert user2["id"] == linked_id
    from src.repositories import user_external_identities_repo

    assert user_external_identities_repo().get_by_user_id("u-victim") is None


def test_bind_subject_hit_on_deactivated_account_refuses_without_touch(sso_pg, pg_engine):
    import sqlalchemy as sa

    user, _ = _bind()
    from src.repositories import user_external_identities_repo

    before = user_external_identities_repo().get_by_user_id(user["id"])["last_login_at"]
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :id"), {"id": user["id"]})

    user2, error = _bind()
    assert user2 is None
    assert error == "deactivated"
    after = user_external_identities_repo().get_by_user_id(user["id"])["last_login_at"]
    assert after == before


def test_bind_deactivated_on_email_attach_path(sso_pg, pg_engine):
    import sqlalchemy as sa

    from src.repositories import users_repo

    users_repo().create(id="u-off", email="user@fabrikam.com", name="Off")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u-off'"))
    user, error = _bind()
    assert user is None
    assert error == "deactivated"


def test_bind_same_tenant_conflicting_subject_refuses_with_diagnostics(sso_pg, caplog):
    """Email recycling at the customer: the successor must not inherit the
    predecessor's Agnes account. WARNING carries the user id and both
    subject GUIDs, no raw emails."""
    user, _ = _bind(subject="oid-old")
    with caplog.at_level(logging.WARNING):
        user2, error = _bind(subject="oid-new")
    assert user2 is None
    assert error == "sso_identity_conflict"
    warning = next(r for r in caplog.records if "conflict" in r.getMessage())
    msg = warning.getMessage()
    assert user["id"] in msg
    assert "oid-old" in msg
    assert "oid-new" in msg
    assert "fabrikam.com" not in msg  # no raw emails in the diagnostics


def test_bind_refuses_a_sign_in_from_another_tenant_of_the_same_provider(sso_pg, caplog):
    """A re-pointed tenant no longer replaces the binding silently: the
    sign-in is refused and an admin relinks the identity."""
    user, _ = _bind(subject="oid-old", tenant_id=OTHER_TENANT)
    with caplog.at_level(logging.WARNING):
        user2, error = _bind(subject="oid-current")
    assert user2 is None
    assert error == "sso_identity_conflict"

    from src.repositories import user_external_identities_repo

    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert (row["tenant_id"], row["subject"]) == (OTHER_TENANT, "oid-old")
    assert any("relink" in r.getMessage() for r in caplog.records)


def test_admin_relink_drops_the_binding_and_the_membership_snapshot(sso_pg):
    client, admin_token = sso_pg
    user, _ = _bind(subject="oid-old", tenant_id=OTHER_TENANT)
    from src.repositories import sharepoint_memberships_repo, user_external_identities_repo

    sharepoint_memberships_repo().replace_user_snapshot(
        user["id"], tenant_id=OTHER_TENANT, object_id="oid-old", account_enabled=True, user_type="Member", members=()
    )
    r = client.post(f"/api/users/{user['id']}/identity-relink", headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200
    assert r.json() == {"user_id": user["id"], "identity_removed": True, "snapshot_dropped": True}
    assert user_external_identities_repo().get_by_user_id(user["id"]) is None
    assert sharepoint_memberships_repo().user_snapshot(user["id"]) is None
    user2, error = _bind(subject="oid-current")
    assert error is None and user2["id"] == user["id"]


def test_bind_race_on_concurrent_first_login_matching_winner(sso_pg, monkeypatch):
    """Unique violation from a concurrent first login: re-read by subject and
    proceed when the winner is the same user."""
    from app.auth.providers import sso

    user, _ = _bind()  # the "winner" row exists

    real_repo = sso.user_external_identities_repo()
    misses = {"by_subject": 1, "by_user": 1}

    class RacingRepo:
        def get_by_subject(self, *a):
            if misses["by_subject"]:
                misses["by_subject"] -= 1
                return None
            return real_repo.get_by_subject(*a)

        def get_by_user_id(self, *a):
            if misses["by_user"]:
                misses["by_user"] -= 1
                return None
            return real_repo.get_by_user_id(*a)

        def __getattr__(self, name):
            return getattr(real_repo, name)

    monkeypatch.setattr(sso, "user_external_identities_repo", lambda: RacingRepo())
    user2, error = _bind()
    assert error is None
    assert user2["id"] == user["id"]


def test_bind_race_with_foreign_winner_refuses(sso_pg, monkeypatch):
    from app.auth.providers import sso

    _bind(email="other@fabrikam.com")  # subject oid-1 belongs to another mailbox's user

    real_repo = sso.user_external_identities_repo()
    misses = {"by_subject": 1}

    class RacingRepo:
        def get_by_subject(self, *a):
            if misses["by_subject"]:
                misses["by_subject"] -= 1
                return None
            return real_repo.get_by_subject(*a)

        def __getattr__(self, name):
            return getattr(real_repo, name)

    monkeypatch.setattr(sso, "user_external_identities_repo", lambda: RacingRepo())
    user, error = _bind(email="user@fabrikam.com")
    assert user is None
    assert error == "sso_identity_conflict"


def test_bind_email_drift_logged_not_rewritten(sso_pg, caplog, pg_engine):
    import sqlalchemy as sa

    user, _ = _bind()
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET email = 'renamed@fabrikam.com' WHERE id = :id"), {"id": user["id"]})
    with caplog.at_level(logging.INFO):
        user2, error = _bind()  # token still asserts user@fabrikam.com
    assert error is None
    assert user2["id"] == user["id"]
    assert any("drift" in r.getMessage() for r in caplog.records)
    from src.repositories import users_repo

    assert users_repo().get_by_id(user["id"])["email"] == "renamed@fabrikam.com"


RENAMED = "renamed@example.com"


def _switch_account_changes(client, admin_token, on: bool = True) -> None:
    body = {"sections": {"features": {"sso_email_follow": on}}}
    saved = client.post("/api/admin/server-config", json=body, headers=_h(admin_token))
    assert saved.status_code == 200, saved.text


def _link_analyst(subject: str = "oid-1") -> None:
    from src.repositories import user_external_identities_repo

    user_external_identities_repo().link(
        user_id="analyst1",
        provider_type="entra_oidc",
        tenant_id=TENANT_GUID.lower(),
        subject=subject,
        email_at_link="analyst@test.com",
    )


def _follow(client, follow_to: str) -> None:
    import asyncio

    from starlette.requests import Request

    from app.auth.providers.sso import follow_idp_email

    asyncio.run(
        follow_idp_email(
            "analyst1",
            follow_to,
            Request({"type": "http", "app": client.app, "headers": []}),
            provider_type="entra_oidc",
            tenant_id=TENANT_GUID.lower(),
            subject="oid-1",
        )
    )


def _email_drift_rows(pg_engine) -> list[dict]:
    import sqlalchemy as sa

    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT user_id, params FROM audit_log WHERE action = 'sso.identity.email_drift'")
        ).mappings()
        return [dict(row) for row in rows]


def test_sso_follow_renames_on_subject_hit(sso_pg):

    from src.repositories import users_repo

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()

    user, error, follow_to = _bind_full(email=RENAMED)

    assert error is None
    assert user["id"] == "analyst1"
    assert follow_to == RENAMED
    _follow(client, follow_to)
    assert users_repo().get_by_id("analyst1")["email"] == RENAMED


def _email_change_sources(pg_engine) -> list[str]:
    import sqlalchemy as sa

    with pg_engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT params FROM audit_log WHERE action = 'user.email_change'")).scalars()
        return [params["source"] for params in rows]


def test_sso_follow_does_nothing_when_switched_off_before_it_runs(sso_pg, pg_engine):

    from src.repositories import users_repo

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()
    _, _, follow_to = _bind_full(email=RENAMED)
    assert follow_to == RENAMED
    _switch_account_changes(client, admin_token, on=False)

    _follow(client, follow_to)

    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"
    assert _email_change_sources(pg_engine) == []


def test_sso_follow_does_nothing_when_the_identity_was_unlinked_before_it_runs(sso_pg, pg_engine):
    from src.repositories import user_external_identities_repo, users_repo

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()
    _, _, follow_to = _bind_full(email=RENAMED)
    assert follow_to == RENAMED
    user_external_identities_repo().unlink("analyst1")

    _follow(client, follow_to)

    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"
    assert _email_change_sources(pg_engine) == []


def test_sso_follow_losing_the_address_race_at_the_rename_is_audited(sso_pg, pg_engine):

    import sqlalchemy as sa

    from src.repositories import users_repo

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()
    _, _, follow_to = _bind_full(email=RENAMED)
    assert follow_to == RENAMED
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION race_for_address() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "IF NEW.email = 'renamed@example.com' THEN "
                "INSERT INTO users (id, email, name) VALUES ('racer', NEW.email, 'Racer'); END IF; "
                "RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER race_for_address BEFORE UPDATE OF email ON users "
                "FOR EACH ROW EXECUTE FUNCTION race_for_address()"
            )
        )

    _follow(client, follow_to)

    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"
    assert _email_drift_rows(pg_engine) == [{"user_id": "analyst1", "params": {"reason": "email_taken"}}]


def test_sso_follow_refuses_listed_address(sso_pg, tmp_path, monkeypatch, pg_engine):
    import yaml

    from app.instance_config import reset_cache
    from src.repositories import users_repo

    monkeypatch.delenv("SEED_ADMIN_EMAIL", raising=False)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"access": {"super_admins": [RENAMED]}}))
    reset_cache()
    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()

    user, error, follow_to = _bind_full(email=RENAMED)

    assert error is None
    assert user["id"] == "analyst1"
    assert follow_to is None
    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"
    assert _email_drift_rows(pg_engine) == [{"user_id": "analyst1", "params": {"reason": "privileged_address"}}]


def test_sso_follow_refuses_an_address_with_records_under_it_but_an_admin_may_take_it(sso_pg, pg_engine):
    import pytest

    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.accounts.email_change import change_account_email
    from src.accounts.errors import AccountChangeRefused
    from src.repositories import chat_session_repo, users_repo

    client, admin_token = sso_pg
    client.app.state.chat_repo = ChatRepository(None)
    _switch_account_changes(client, admin_token)
    _link_analyst()
    chat_session_repo().create_session(user_email=RENAMED, surface=Surface.WEB)

    user, error, follow_to = _bind_full(email=RENAMED)

    assert error is None
    assert user["id"] == "analyst1"
    assert follow_to is None
    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"
    assert _email_drift_rows(pg_engine) == [{"user_id": "analyst1", "params": {"reason": "address_has_references"}}]
    with pytest.raises(AccountChangeRefused) as refused:
        change_account_email("analyst1", RENAMED, actor_id="analyst1", source="sso")
    assert refused.value.code == "address_has_references"
    assert users_repo().get_by_id("analyst1")["email"] == "analyst@test.com"

    changed = client.post("/api/users/analyst1/email", json={"email": RENAMED}, headers=_h(admin_token))

    assert changed.status_code == 200, changed.text
    assert changed.json()["orphans_adopted"] == {"chat_sessions.user_email": 1}
    assert users_repo().get_by_id("analyst1")["email"] == RENAMED


def test_sso_follow_off_when_switch_off(sso_pg, pg_engine):
    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token, on=False)
    _link_analyst()

    user, error, follow_to = _bind_full(email=RENAMED)

    assert error is None
    assert user["id"] == "analyst1"
    assert follow_to is None
    assert _email_drift_rows(pg_engine) == []


def test_sso_follow_refused_while_google_sign_in_is_offered(sso_pg, pg_engine, monkeypatch):
    from app.auth.providers import google

    monkeypatch.setattr(google, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(google, "GOOGLE_CLIENT_SECRET", "client-secret")
    _link_analyst()

    user, error, follow_to = _bind_full(email=RENAMED)

    assert error is None
    assert user["id"] == "analyst1"
    assert follow_to is None
    assert _email_drift_rows(pg_engine) == [{"user_id": "analyst1", "params": {"reason": "other_email_sign_in"}}]


def test_preview_binding_reports_rename(sso_pg):
    from app.auth.providers.sso import preview_binding

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst()

    preview = preview_binding(provider_type="entra_oidc", subject="oid-1", tenant_id=TENANT_GUID.lower(), email=RENAMED)

    assert preview["outcome"] == "rename"
    assert preview["account_email"] == "analyst@test.com"


def test_bind_okta_first_login_links_sub_under_the_issuer(sso_okta_pg):
    user, error = _bind_okta()
    assert error is None
    assert user["email"] == "user@example.com"

    from src.repositories import user_external_identities_repo

    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert row["provider_type"] == "okta_oidc"
    assert row["tenant_id"] == OKTA_ISSUER
    assert row["subject"] == "00u1abcDEF"


def test_bind_okta_attaches_to_existing_account_case_insensitively(sso_okta_pg):
    from src.repositories import users_repo

    users_repo().create(id="u-exist", email="user@example.com", name="Existing")
    user, error = _bind_okta()
    assert error is None
    assert user["id"] == "u-exist"


def test_bind_okta_later_login_matches_by_sub_not_email(sso_okta_pg):
    from src.repositories import users_repo

    users_repo().create(id="u-victim", email="victim@example.com", name="Victim")
    user, _ = _bind_okta()
    user2, error = _bind_okta(email="victim@example.com")
    assert error is None
    assert user2["id"] == user["id"]


def test_bind_okta_conflicting_sub_for_the_same_mailbox_refuses(sso_okta_pg):
    _bind_okta(subject="00u-old")
    user, error = _bind_okta(subject="00u-new")
    assert user is None
    assert error == "sso_identity_conflict"


def test_bind_okta_does_not_collide_with_an_entra_binding_of_the_same_subject_string(sso_okta_pg):
    """The uniqueness key carries the provider type: an Okta ``sub`` equal
    to an Entra ``oid`` string lives in a different realm."""
    from src.repositories import users_repo

    users_repo().create(id="u-entra", email="entra@example.com", name="E")
    from src.repositories import user_external_identities_repo

    user_external_identities_repo().link(
        user_id="u-entra",
        provider_type="entra_oidc",
        tenant_id=OKTA_ISSUER,
        subject="00u1abcDEF",
        email_at_link="entra@example.com",
    )
    user, error = _bind_okta()
    assert error is None
    assert user["id"] != "u-entra"


def test_bind_okta_replaces_a_stale_entra_binding_after_preset_switch(sso_okta_pg, caplog):
    """The instance used to sign this person in through Entra; after the
    admin switched the preset to Okta the old binding is unreachable and
    self-heals on the next sign-in, exactly like a re-pointed tenant."""
    user, _ = _bind(email="user@example.com")
    with caplog.at_level(logging.WARNING):
        user2, error = _bind_okta()
    assert error is None
    assert user2["id"] == user["id"]

    from src.repositories import user_external_identities_repo

    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert (row["provider_type"], row["tenant_id"], row["subject"]) == ("okta_oidc", OKTA_ISSUER, "00u1abcDEF")
    assert any("replac" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# login route (authlib client faked)
# ---------------------------------------------------------------------------


def test_login_redirects_with_select_account_prompt(sso_pg, monkeypatch):
    client, _ = sso_pg
    fake = _install_fake_client(monkeypatch)
    r = client.get("/auth/sso/login", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert fake.authorize_kwargs["prompt"] == "select_account"
    assert fake.authorize_kwargs["redirect_uri"].endswith("/auth/sso/callback")


def test_login_okta_sends_no_prompt_parameter(sso_okta_pg, monkeypatch):
    client, _ = sso_okta_pg
    fake = _install_fake_client(monkeypatch)
    r = client.get("/auth/sso/login", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert "prompt" not in fake.authorize_kwargs
    assert fake.authorize_kwargs["redirect_uri"].endswith("/auth/sso/callback")


def test_oauth_client_discovers_from_the_issuer_and_refreshes_on_preset_change(sso_pg):
    from app.auth.providers import sso
    from src.repositories import sso_config_repo

    entra_client = sso._oauth_client()
    assert entra_client is not None
    assert entra_client._server_metadata_url == (
        f"https://login.microsoftonline.com/{TENANT_GUID}/v2.0/.well-known/openid-configuration"
    )
    sso_config_repo().upsert_config(
        preset="okta",
        issuer=OKTA_ISSUER + "/",
        client_id="app-client-id",
        display_name="Example Okta",
        allowed_email_domains=["example.com"],
        enabled=True,
        updated_by="admin1",
    )
    okta_client = sso._oauth_client()
    assert okta_client is not entra_client
    assert okta_client._server_metadata_url == "https://example.okta.com/.well-known/openid-configuration"


@pytest.mark.parametrize(
    "metadata",
    [
        _okta_metadata(token_endpoint="https://evil.example/token"),
        _okta_metadata(jwks_uri="http://example.okta.com/oauth2/v1/keys"),
        _okta_metadata(authorization_endpoint=""),
        _okta_metadata(issuer="https://other.example"),
    ],
)
def test_login_okta_refuses_a_discovery_document_off_the_issuer_host(sso_okta_pg, monkeypatch, caplog, metadata):
    client, _ = sso_okta_pg
    fake = _install_fake_client(monkeypatch, metadata=metadata)
    with caplog.at_level(logging.ERROR):
        r = client.get("/auth/sso/login", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/login?error=sso_oauth_failed"
    assert not fake.authorize_kwargs
    assert any("discovery document refused" in rec.getMessage() for rec in caplog.records)


def test_login_entra_does_not_consult_the_discovery_document(sso_pg, monkeypatch):
    client, _ = sso_pg
    fake = _install_fake_client(monkeypatch, metadata={"token_endpoint": "https://evil.example/token"})
    r = client.get("/auth/sso/login", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert fake.authorize_kwargs["prompt"] == "select_account"


def test_okta_client_is_registered_with_the_guarded_transport(sso_okta_pg):
    import httpx2
    from authlib.integrations.httpx_client import AsyncOAuth2Client

    from app.auth.providers import sso
    from src.net.ssrf_safe_client import SSRFGuardHttpx2AsyncTransport

    client = sso._oauth_client()
    transport = client.client_kwargs["transport"]
    assert isinstance(transport, SSRFGuardHttpx2AsyncTransport)
    assert transport._https_only is True
    assert issubclass(AsyncOAuth2Client, httpx2.AsyncClient)
    assert isinstance(transport, httpx2.AsyncHTTPTransport)


def test_okta_discovery_is_fetched_through_the_guarded_transport(sso_okta_pg, monkeypatch):
    import asyncio

    import httpx2

    from app.auth.providers import sso
    from src.net import ssrf_safe_client

    monkeypatch.setattr(ssrf_safe_client, "resolve_safe", lambda url, **kwargs: (True, "", "93.184.216.34"))
    seen: dict[str, str | None] = {}

    async def wire(self, request):
        seen["url"] = str(request.url)
        seen["host"] = request.headers.get("Host")
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx2.Response(200, json=_okta_metadata(), request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", wire)
    client = sso._oauth_client()
    metadata = asyncio.run(client.load_server_metadata())
    assert metadata["issuer"] == OKTA_ISSUER
    assert seen["url"].startswith("https://93.184.216.34/")
    assert seen["host"] == "example.okta.com"
    assert seen["sni"] == "example.okta.com"


def test_login_404_when_disabled(sso_pg, monkeypatch):
    client, _ = sso_pg
    from src.repositories import sso_config_repo

    sso_config_repo().set_enabled(False, updated_by="admin1")
    _install_fake_client(monkeypatch)
    assert client.get("/auth/sso/login", follow_redirects=False).status_code == 404


def test_login_404_when_not_in_allowlist(sso_pg, monkeypatch):
    client, _ = sso_pg
    monkeypatch.setenv("AGNES_AUTH_PROVIDERS", "password")
    _install_fake_client(monkeypatch)
    assert client.get("/auth/sso/login", follow_redirects=False).status_code == 404
    assert client.get("/auth/sso/callback", follow_redirects=False).status_code == 404


# ---------------------------------------------------------------------------
# callback (code exchange faked)
# ---------------------------------------------------------------------------


def _run_flow(client, monkeypatch, *, userinfo, next_path=None, exchange_error=None, **fake_kwargs):
    fake = _install_fake_client(
        monkeypatch,
        token={"userinfo": userinfo} if userinfo is not None else {},
        exchange_error=exchange_error,
        **fake_kwargs,
    )
    url = "/auth/sso/login" + (f"?next={next_path}" if next_path else "")
    r1 = client.get(url, follow_redirects=False)
    assert r1.status_code in (302, 307)
    r2 = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    return fake, r2


def test_callback_happy_path_sets_cookie_and_links(sso_pg, monkeypatch, pg_engine):
    import sqlalchemy as sa

    client, _ = sso_pg
    _, r = _run_flow(client, monkeypatch, userinfo=_userinfo(), next_path="/catalog")
    assert r.status_code == 302
    assert r.headers["location"] == "/catalog"
    assert "access_token" in r.headers.get("set-cookie", "")

    from src.repositories import user_external_identities_repo, users_repo

    user = users_repo().get_by_email("user@fabrikam.com")
    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert row["subject"] == _userinfo()["oid"].lower()
    assert row["tenant_id"] == TENANT_GUID.lower()
    with pg_engine.connect() as conn:
        actions = [x[0] for x in conn.execute(sa.text("SELECT action FROM audit_log")).fetchall()]
    assert "sso.identity.linked" in actions
    # The completed sign-in itself is recorded too (tests/test_audit_login.py
    # guards every cookie-minting provider).
    assert "login_success" in actions


def test_callback_renames_a_linked_account_after_the_response(sso_pg, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin_token = sso_pg
    _switch_account_changes(client, admin_token)
    _link_analyst(subject=_userinfo()["oid"].lower())

    _, r = _run_flow(client, monkeypatch, userinfo=_userinfo(email="renamed@fabrikam.com"))

    assert r.status_code == 302
    assert users_repo().get_by_id("analyst1")["email"] == "renamed@fabrikam.com"
    assert _email_change_sources(pg_engine) == ["sso"]


def test_callback_okta_happy_path_binds_sub_under_issuer(sso_okta_pg, monkeypatch, pg_engine):
    import sqlalchemy as sa

    client, _ = sso_okta_pg
    _, r = _run_flow(client, monkeypatch, userinfo=_okta_userinfo(), next_path="/catalog")
    assert r.status_code == 302
    assert r.headers["location"] == "/catalog"
    assert "access_token" in r.headers.get("set-cookie", "")

    from src.repositories import user_external_identities_repo, users_repo

    user = users_repo().get_by_email("user@example.com")
    assert user["name"] == "Example User"
    row = user_external_identities_repo().get_by_user_id(user["id"])
    assert (row["provider_type"], row["tenant_id"], row["subject"]) == ("okta_oidc", OKTA_ISSUER, "00u1abcDEF")
    with pg_engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT action, params FROM audit_log")).fetchall()
    linked = [x for x in rows if x[0] == "sso.identity.linked"]
    assert linked and "okta_oidc" in str(linked[0][1])


def test_callback_okta_refuses_a_discovery_document_off_the_issuer_host(sso_okta_pg, monkeypatch):
    client, _ = sso_okta_pg
    fake = _install_fake_client(monkeypatch, token={"userinfo": _okta_userinfo()})
    r1 = client.get("/auth/sso/login", follow_redirects=False)
    assert r1.status_code in (302, 307)
    fake.metadata = _okta_metadata(token_endpoint="https://evil.example/token")
    r2 = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert r2.headers["location"] == "/login?error=sso_oauth_failed"
    assert fake.authorize_access_token.await_count == 0
    assert "access_token" not in r2.headers.get("set-cookie", "")


def test_callback_okta_error_paths(sso_okta_pg, monkeypatch):
    client, _ = sso_okta_pg
    unverified = _okta_userinfo()
    del unverified["email_verified"]
    cases = [
        (_okta_userinfo(email=""), "sso_no_email"),
        (_okta_userinfo(email_verified=False), "sso_email_unverified"),
        (unverified, "sso_oauth_failed"),
        (_okta_userinfo(sub=""), "sso_no_subject"),
        (_okta_userinfo(iss="https://other.okta.com"), "sso_wrong_issuer"),
        (_okta_userinfo(aud="someone-else"), "sso_wrong_audience"),
        (_okta_userinfo(email="user@evil.example"), "domain_not_allowed"),
    ]
    for userinfo, expected in cases:
        _, r = _run_flow(client, monkeypatch, userinfo=userinfo)
        assert r.status_code in (302, 307), expected
        assert r.headers["location"] == f"/login?error={expected}"
        assert "access_token" not in r.headers.get("set-cookie", "")


def _okta_id_token_without_email_verified():
    claims = _okta_userinfo()
    del claims["email_verified"]
    return claims


_OKTA_USERINFO_ANSWER = {"sub": "00u1abcDEF", "email": "user@example.com", "email_verified": True}


def test_callback_okta_reads_email_verified_from_userinfo_when_the_id_token_omits_it(sso_okta_pg, monkeypatch):
    client, _ = sso_okta_pg
    fake, r = _run_flow(
        client,
        monkeypatch,
        userinfo=_okta_id_token_without_email_verified(),
        userinfo_response=_OKTA_USERINFO_ANSWER,
        next_path="/catalog",
    )
    assert r.headers["location"] == "/catalog"
    assert "access_token" in r.headers.get("set-cookie", "")
    assert fake.userinfo.await_count == 1

    from src.repositories import user_external_identities_repo, users_repo

    user = users_repo().get_by_email("user@example.com")
    assert user_external_identities_repo().get_by_user_id(user["id"])["subject"] == "00u1abcDEF"


def test_callback_okta_userinfo_cannot_verify_a_different_identity(sso_okta_pg, monkeypatch):
    client, _ = sso_okta_pg
    without_claim = _okta_id_token_without_email_verified()
    off_host = _okta_metadata(userinfo_endpoint="https://evil.example/userinfo")
    cases = [
        (without_claim, {**_OKTA_USERINFO_ANSWER, "sub": "00uSOMEONEELSE"}, None, 1, "sso_email_unverified"),
        (without_claim, {**_OKTA_USERINFO_ANSWER, "email": "other@example.com"}, None, 1, "sso_email_unverified"),
        (without_claim, {**_OKTA_USERINFO_ANSWER, "email_verified": False}, None, 1, "sso_email_unverified"),
        (without_claim, {"sub": "00u1abcDEF", "email": "user@example.com"}, None, 1, "sso_email_unverified"),
        (without_claim, _OKTA_USERINFO_ANSWER, _okta_metadata(userinfo_endpoint=None), 0, "sso_email_unverified"),
        (_okta_userinfo(email_verified=False), _OKTA_USERINFO_ANSWER, None, 0, "sso_email_unverified"),
        (without_claim, _OKTA_USERINFO_ANSWER, off_host, 0, "sso_oauth_failed"),
        (without_claim, None, None, 1, "sso_oauth_failed"),
    ]
    for id_token, answer, metadata, expected_calls, expected_error in cases:
        fake, r = _run_flow(client, monkeypatch, userinfo=id_token, userinfo_response=answer, metadata=metadata)
        assert r.headers["location"] == f"/login?error={expected_error}", answer
        assert "access_token" not in r.headers.get("set-cookie", "")
        assert fake.userinfo.await_count == expected_calls, answer


def test_callback_okta_userinfo_transport_error_is_handled_not_swallowed(sso_okta_pg, monkeypatch, caplog):
    client, _ = sso_okta_pg
    with caplog.at_level(logging.ERROR, logger="app.auth.providers.sso"):
        fake, r = _run_flow(
            client, monkeypatch, userinfo=_okta_id_token_without_email_verified(), userinfo_response=None
        )
    assert r.headers["location"] == "/login?error=sso_oauth_failed"
    assert "access_token" not in r.headers.get("set-cookie", "")
    assert fake.userinfo.await_count == 1
    messages = [rec.getMessage() for rec in caplog.records]
    assert "SSO userinfo request failed: ConnectError" in messages
    assert not any("SSO OAuth callback failed" in m for m in messages)


def test_callback_okta_second_login_is_a_subject_hit(sso_okta_pg, monkeypatch):
    from src.repositories import user_external_identities_repo, users_repo

    client, _ = sso_okta_pg
    _run_flow(client, monkeypatch, userinfo=_okta_userinfo())
    first = users_repo().get_by_email("user@example.com")
    client.cookies.clear()
    _, r = _run_flow(client, monkeypatch, userinfo=_okta_userinfo(email="renamed@example.com"))
    assert r.status_code == 302

    assert users_repo().get_by_email("renamed@example.com")["id"] == first["id"]
    assert users_repo().get_by_email("user@example.com") is None
    assert user_external_identities_repo().count() == 1


def test_callback_error_paths(sso_pg, monkeypatch):
    client, _ = sso_pg
    cases = [
        (_userinfo(email="", preferred_username=""), "sso_no_email"),
        (_userinfo(oid=""), "sso_no_subject"),
        (_userinfo(tid=OTHER_TENANT), "sso_wrong_tenant"),
        (_userinfo(email="user@evil.example"), "domain_not_allowed"),
    ]
    for userinfo, expected in cases:
        _, r = _run_flow(client, monkeypatch, userinfo=userinfo)
        assert r.status_code in (302, 307), expected
        assert r.headers["location"] == f"/login?error={expected}"
        assert "access_token" not in r.headers.get("set-cookie", "")


def test_callback_oauth_error_redirects_and_logs_type_only(sso_pg, monkeypatch, caplog):
    from authlib.integrations.base_client.errors import OAuthError

    client, _ = sso_pg
    with caplog.at_level(logging.ERROR):
        _, r = _run_flow(
            client,
            monkeypatch,
            userinfo=None,
            exchange_error=OAuthError(error="bad\r\nstate", description="forged line"),
        )
    assert r.headers["location"] == "/login?error=sso_oauth_failed"
    joined = " ".join(rec.getMessage() for rec in caplog.records)
    assert "OAuthError" in joined
    assert "forged line" not in joined and "bad" not in joined


def test_callback_deactivated_user(sso_pg, monkeypatch, pg_engine):
    import sqlalchemy as sa

    client, _ = sso_pg
    from src.repositories import users_repo

    users_repo().create(id="u-off", email="user@fabrikam.com", name="Off")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u-off'"))
    _, r = _run_flow(client, monkeypatch, userinfo=_userinfo())
    assert r.headers["location"] == "/login?error=deactivated"


class _GraphResponse:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body

    def raise_for_status(self):
        import requests

        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self._body


def _fake_graph(monkeypatch, response: _GraphResponse) -> list:
    calls: list = []
    monkeypatch.delenv("AGNES_MICROSOFT_GRAPH_MOCK_GROUPS", raising=False)

    def fake_get(url, headers=None, timeout=None):
        calls.append(headers)
        return response

    monkeypatch.setattr("app.auth.microsoft_group_sync.requests.get", fake_get)
    return calls


def _set_sso_group_sync(client, admin_token, enabled: bool):
    r = client.post(
        "/api/admin/server-config",
        json={"sections": {"auth": {"sso": {"group_sync_enabled": enabled}}}, "confirm_danger": True},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["restart_required"] is False


def _signed_in_sso(client, monkeypatch):
    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo(), "access_token": "graph-token"})
    client.get("/auth/sso/login", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    return fake, r


def _microsoft_sync_groups(user_id: str) -> list[str]:
    from src.repositories import user_group_members_repo

    rows = user_group_members_repo().list_groups_with_meta_for_user(user_id)
    return sorted(row["name"] for row in rows if row["source"] == "microsoft_sync")


def test_callback_entra_group_sync_on_mirrors_microsoft_sync_memberships(sso_pg, monkeypatch):
    client, admin_token = sso_pg
    _set_sso_group_sync(client, admin_token, True)
    calls = _fake_graph(
        monkeypatch,
        _GraphResponse(
            200,
            {
                "value": [
                    {"@odata.type": "#microsoft.graph.group", "id": "g-1", "mail": "eng@fabrikam.com"},
                    {"@odata.type": "#microsoft.graph.group", "id": "g-2", "displayName": "Finance"},
                ]
            },
        ),
    )
    fake, r = _signed_in_sso(client, monkeypatch)

    assert fake.authorize_kwargs["scope"] == "openid email profile GroupMember.Read.All"
    assert r.status_code == 302 and "access_token" in r.headers.get("set-cookie", "")
    assert calls == [{"Authorization": "Bearer graph-token"}]
    from src.repositories import users_repo

    user = users_repo().get_by_email("user@fabrikam.com")
    assert _microsoft_sync_groups(user["id"]) == ["entra:g-1", "entra:g-2"]


def test_callback_entra_group_sync_off_requests_no_scope_and_writes_nothing(sso_pg, monkeypatch):
    client, _ = sso_pg
    calls = _fake_graph(monkeypatch, _GraphResponse(200, {"value": [{"id": "g-1"}]}))
    fake, r = _signed_in_sso(client, monkeypatch)

    assert "scope" not in fake.authorize_kwargs
    assert r.status_code == 302 and "access_token" in r.headers.get("set-cookie", "")
    assert calls == []
    from src.repositories import users_repo

    user = users_repo().get_by_email("user@fabrikam.com")
    assert _microsoft_sync_groups(user["id"]) == []


def test_callback_entra_group_sync_graph_failure_keeps_memberships_and_signs_in(sso_pg, monkeypatch):
    client, admin_token = sso_pg
    _set_sso_group_sync(client, admin_token, True)
    _fake_graph(monkeypatch, _GraphResponse(200, {"value": [{"id": "g-1", "mail": "eng@fabrikam.com"}]}))
    _signed_in_sso(client, monkeypatch)
    client.cookies.clear()

    _fake_graph(monkeypatch, _GraphResponse(403, {"error": {"code": "Authorization_RequestDenied"}}))
    _, r = _signed_in_sso(client, monkeypatch)

    assert r.status_code == 302 and "access_token" in r.headers.get("set-cookie", "")
    from src.repositories import users_repo

    user = users_repo().get_by_email("user@fabrikam.com")
    assert _microsoft_sync_groups(user["id"]) == ["entra:g-1"]


def test_callback_okta_with_group_sync_on_never_reaches_graph(sso_okta_pg, monkeypatch):
    client, admin_token = sso_okta_pg
    _set_sso_group_sync(client, admin_token, True)
    calls = _fake_graph(monkeypatch, _GraphResponse(200, {"value": [{"id": "g-1"}]}))
    fake = _install_fake_client(monkeypatch, token={"userinfo": _okta_userinfo(), "access_token": "okta-token"})
    client.get("/auth/sso/login", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)

    assert "scope" not in fake.authorize_kwargs
    assert r.status_code == 302 and "access_token" in r.headers.get("set-cookie", "")
    assert calls == []


def test_callback_entra_group_sync_never_adopts_a_legacy_name_keyed_group(sso_pg, monkeypatch):
    from app.auth.microsoft_group_sync import MICROSOFT_SYNC_SENTINEL
    from src.repositories import user_groups_repo, users_repo

    client, admin_token = sso_pg
    legacy = user_groups_repo().ensure("finance", description="legacy", created_by=MICROSOFT_SYNC_SENTINEL)
    _set_sso_group_sync(client, admin_token, True)
    _fake_graph(monkeypatch, _GraphResponse(200, {"value": [{"id": "g-9", "displayName": "Finance"}]}))
    _signed_in_sso(client, monkeypatch)

    assert user_groups_repo().get(legacy["id"])["name"] == "finance"
    user = users_repo().get_by_email("user@fabrikam.com")
    assert _microsoft_sync_groups(user["id"]) == ["entra:g-9"]


# ---------------------------------------------------------------------------
# admin test sign-in (?mode=test)
# ---------------------------------------------------------------------------


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _test_result(client, callback) -> dict:
    assert callback.status_code == 303, callback.text
    assert callback.headers["location"] == "/admin/sso/test-result"
    r = client.get("/api/admin/sso/test-result")
    assert r.status_code == 200, r.text
    return r.json()


def test_test_mode_requires_admin(sso_pg, monkeypatch):
    client, _ = sso_pg
    _install_fake_client(monkeypatch)
    from app.auth.jwt import create_access_token

    r = client.get("/auth/sso/login?mode=test", follow_redirects=False)
    assert r.status_code == 403
    analyst = create_access_token("analyst1", "analyst@test.com")
    r = client.get("/auth/sso/login?mode=test", headers=_h(analyst), follow_redirects=False)
    assert r.status_code == 403


def test_test_mode_works_pre_enable_and_outside_allowlist_without_side_effects(sso_pg, monkeypatch):
    """The whole point of inline gating: reachable with enabled=false AND
    with an explicit allowlist not naming sso — and side-effect-free."""
    client, admin_token = sso_pg
    from src.repositories import sso_config_repo, user_external_identities_repo, users_repo

    sso_config_repo().set_enabled(False, updated_by="admin1")
    monkeypatch.setenv("AGNES_AUTH_PROVIDERS", "password")

    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo()})
    client.cookies.set("access_token", admin_token)
    r1 = client.get("/auth/sso/login?mode=test", follow_redirects=False)
    assert r1.status_code in (302, 307)
    assert fake.authorize_kwargs["prompt"] == "select_account"

    r2 = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    result = _test_result(client, r2)
    assert result["subject"].lower() == _userinfo()["oid"].lower()
    assert result["realm"].lower() == TENANT_GUID.lower()
    assert result["email"] == "user@fabrikam.com"

    # Side-effect-free: no user row, no identity row, no session cookie.
    assert users_repo().get_by_email("user@fabrikam.com") is None
    assert user_external_identities_repo().count() == 0
    assert "access_token" not in r2.headers.get("set-cookie", "")


def test_test_mode_okta_renders_sub_and_issuer_and_predicts_attach(sso_okta_pg, monkeypatch):
    client, admin_token = sso_okta_pg
    from src.repositories import user_external_identities_repo, users_repo

    users_repo().create(id="u-exist", email="user@example.com", name="Existing")
    fake = _install_fake_client(monkeypatch, token={"userinfo": _okta_userinfo()})
    client.cookies.set("access_token", admin_token)
    r1 = client.get("/auth/sso/login?mode=test", follow_redirects=False)
    assert r1.status_code in (302, 307)
    assert "prompt" not in fake.authorize_kwargs

    r2 = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    result = _test_result(client, r2)
    assert result["subject"] == "00u1abcDEF"
    assert result["realm"] == OKTA_ISSUER
    assert (result["subject_claim"], result["realm_claim"]) == ("sub", "iss")
    assert result["preset_label"] == "Okta"
    assert (result["binding_outcome"], result["binding_account_email"]) == ("attach", "user@example.com")
    assert user_external_identities_repo().count() == 0
    assert "access_token" not in r2.headers.get("set-cookie", "")


def test_test_mode_okta_reports_issuer_mismatch(sso_okta_pg, monkeypatch):
    client, admin_token = sso_okta_pg
    fake = _install_fake_client(monkeypatch, token={"userinfo": _okta_userinfo(iss="https://other.okta.com")})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert _test_result(client, r)["error"] == "sso_wrong_issuer"


def test_test_mode_reports_domain_verdict(sso_pg, monkeypatch):
    client, admin_token = sso_pg
    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo(email="user@evil.example")})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    result = _test_result(client, r)
    assert (result["domain"], result["domain_allowed"]) == ("evil.example", False)
    assert fake.authorize_access_token.await_count == 1


def test_test_mode_callback_reverifies_admin_session(sso_pg, monkeypatch):
    """A stashed test marker must not complete for a session that is no
    longer (or never was) an admin."""
    client, admin_token = sso_pg
    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo()})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)

    client.cookies.delete("access_token")
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert r.status_code == 403

    from src.repositories import users_repo

    assert users_repo().get_by_email("user@fabrikam.com") is None


def test_test_mode_requires_configured(sso_pg, monkeypatch):
    client, admin_token = sso_pg
    from src.repositories import sso_config_repo

    sso_config_repo().clear_client_secret()
    _install_fake_client(monkeypatch)
    client.cookies.set("access_token", admin_token)
    r = client.get("/auth/sso/login?mode=test", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/login?error=sso_not_configured"


# ---------------------------------------------------------------------------
# login page button + error copy
# ---------------------------------------------------------------------------


def _sso_button(client):
    providers = client.get("/api/auth/login-options").json()["providers"]
    return next((p for p in providers if p["name"] == "sso"), None)


def test_login_options_offer_sso_button_with_display_name(sso_pg):
    client, _ = sso_pg
    button = _sso_button(client)
    assert button["label"] == "Continue with Fabrikam"
    assert button["url"].startswith("/auth/sso/login")


def test_login_options_hide_button_when_disabled(sso_pg):
    client, _ = sso_pg
    from src.repositories import sso_config_repo

    sso_config_repo().set_enabled(False, updated_by="admin1")
    assert _sso_button(client) is None


def test_login_options_carry_sso_error_copy(sso_pg):
    client, _ = sso_pg
    for code in (
        "sso_not_configured",
        "sso_oauth_failed",
        "sso_no_email",
        "sso_no_subject",
        "sso_wrong_tenant",
        "sso_wrong_issuer",
        "sso_wrong_audience",
        "sso_email_unverified",
        "sso_identity_conflict",
    ):
        assert client.get("/api/auth/login-options", params={"error": code}).json()["error"], code


def test_startup_warning_names_the_preset_and_locator(sso_okta_pg):
    from app.auth.providers.sso import startup_warnings

    [message] = startup_warnings()
    assert "Okta" in message
    assert OKTA_ISSUER in message
    assert "example.com" in message


def test_concurrent_normal_flow_does_not_hijack_test_mode(sso_pg, monkeypatch):
    """The test marker is bound to ITS flow's OAuth state: an admin starting
    a normal sign-in in a second tab must neither consume the marker (which
    would turn the test callback into a REAL sign-in) nor inherit it."""
    client, admin_token = sso_pg
    from src.repositories import user_external_identities_repo, users_repo

    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo()})
    client.cookies.set("access_token", admin_token)

    # Tab A: admin test flow.
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    test_state = fake.last_state
    # Tab B: a normal flow in the same browser session.
    client.get("/auth/sso/login", follow_redirects=False)
    normal_state = fake.last_state
    assert normal_state != test_state

    # Tab A's callback still runs as a TEST: result page, no side effects.
    r = client.get(f"/auth/sso/callback?code=x&state={test_state}", follow_redirects=False)
    _test_result(client, r)
    assert users_repo().get_by_email("user@fabrikam.com") is None
    assert user_external_identities_repo().count() == 0
    assert "access_token" not in r.headers.get("set-cookie", "")

    # Tab B's callback still runs as a NORMAL sign-in.
    r = client.get(f"/auth/sso/callback?code=x&state={normal_state}", follow_redirects=False)
    assert r.status_code == 302
    assert "access_token" in r.headers.get("set-cookie", "")
    assert users_repo().get_by_email("user@fabrikam.com") is not None


def test_test_mode_predicts_deactivated_refusal(sso_pg, monkeypatch, pg_engine):
    """The test page must apply the real binding checks read-only: a
    deactivated account renders as a refusal, not 'every check passed'."""
    import sqlalchemy as sa

    client, admin_token = sso_pg
    from src.repositories import users_repo

    users_repo().create(id="u-off", email="user@fabrikam.com", name="Off")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u-off'"))

    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo()})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert _test_result(client, r)["binding_refusal"] == "deactivated"


def test_test_mode_predicts_identity_conflict(sso_pg, monkeypatch):
    client, admin_token = sso_pg
    _bind(subject="oid-old")  # binds user@fabrikam.com's account to oid-old

    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo(oid="oid-new")})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert _test_result(client, r)["binding_refusal"] == "sso_identity_conflict"


def test_test_mode_predicts_the_other_tenant_refusal(sso_pg, monkeypatch):
    """A user bound in another tenant of the same provider: the real callback
    refuses, and the test page must say so."""
    client, admin_token = sso_pg
    _bind(subject="oid-old", tenant_id=OTHER_TENANT)  # stale, other tenant

    fake = _install_fake_client(monkeypatch, token={"userinfo": _userinfo()})
    client.cookies.set("access_token", admin_token)
    client.get("/auth/sso/login?mode=test", follow_redirects=False)
    r = client.get(f"/auth/sso/callback?code=x&state={fake.last_state}", follow_redirects=False)
    assert _test_result(client, r)["binding_refusal"] == "sso_identity_conflict"
