from __future__ import annotations

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from tests._fake_okta import FakeOkta
from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/admin/group-sources/okta"
ADMIN_EMAIL = "admin@test.com"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app.auth.jwt import create_access_token

    yield client, admin_token, create_access_token("analyst1", "analyst@test.com"), pg_engine
    from app.auth.group_sources import okta

    okta.set_client_factory(None)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _connect_fake(client, admin_token) -> FakeOkta:
    from app.auth.group_sources import okta
    from app.auth.group_sources.okta_client import OktaClient

    public_jwk = client.post(f"{BASE}/key", headers=_h(admin_token)).json()["public_jwk"]
    fake = FakeOkta(public_jwk=public_jwk)
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    return fake


def _configure(client, admin_token, **overrides):
    body = {"domain": "acme.okta.com", "client_id": "0oaCLIENT", "group_prefix": ""}
    body.update(overrides)
    return client.put(f"{BASE}/config", json=body, headers=_h(admin_token))


def _actions(pg_engine) -> list[str]:
    with pg_engine.connect() as conn:
        return [r[0] for r in conn.execute(sa.text("SELECT action FROM audit_log ORDER BY timestamp")).fetchall()]


def test_admin_gate(env):
    client, admin_token, analyst_token, _ = env
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=_h(analyst_token)).status_code == 403
    assert client.get(BASE, headers=_h(admin_token)).status_code == 200


def test_unconfigured_status(env):
    client, admin_token, _, _ = env
    body = client.get(BASE, headers=_h(admin_token)).json()
    assert (body["enabled"], body["domain"], body["key_present"], body["public_jwk"]) == (False, "", False, None)
    assert body["vault_ready"] is True


def test_config_is_validated_and_saved(env):
    client, admin_token, _, pg_engine = env
    assert _configure(client, admin_token, domain="https://acme.okta.com").status_code == 422
    first = _configure(client, admin_token, client_id="  ")
    assert first.status_code == 200, first.text
    status = client.get(BASE, headers=_h(admin_token)).json()
    assert (status["domain"], status["client_id"], status["enabled"]) == ("acme.okta.com", "", False)
    enable = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["test"]
    assert (enable["ok"], enable["error_code"]) == (False, "not_configured")
    resp = _configure(client, admin_token, group_prefix="agnes-")
    assert resp.status_code == 200, resp.text
    assert (resp.json()["domain"], resp.json()["group_prefix"]) == ("acme.okta.com", "agnes-")
    assert "group_source.config_update" in _actions(pg_engine)


def test_key_generation_returns_only_the_public_part(env):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    client, admin_token, _, pg_engine = env
    resp = client.post(f"{BASE}/key", headers=_h(admin_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["key_present"] is True and set(body["public_jwk"]) == {"kty", "n", "e", "kid", "use", "alg"}
    stored = system_secrets_repo().get(okta_config.VAULT_KEY)
    assert stored and stored.splitlines()[1] not in resp.text
    assert body["public_jwk"]["kid"] in body["it_request"]
    with pg_engine.connect() as conn:
        audit_text = str(conn.execute(sa.text("SELECT params FROM audit_log")).fetchall())
    assert stored.splitlines()[1] not in audit_text


def test_no_endpoint_ever_returns_the_signing_key(env):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    client, admin_token, _, _ = env
    _configure(client, admin_token)
    _connect_fake(client, admin_token)
    marker = system_secrets_repo().get(okta_config.VAULT_KEY).splitlines()[1]
    for method, path in [("GET", BASE), ("GET", f"{BASE}/bindings"), ("POST", f"{BASE}/test")]:
        resp = client.request(method, path, headers=_h(admin_token), json={} if method == "POST" else None)
        assert marker not in resp.text


def test_missing_vault_key_is_a_409(env, monkeypatch):
    client, admin_token, _, _ = env
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    _reset_ephemeral_key_for_tests()
    resp = client.post(f"{BASE}/key", headers=_h(admin_token))
    assert resp.status_code == 409 and "vault_key_not_configured" in resp.text


def test_test_reports_groups_for_the_admins_own_login(env):
    client, admin_token, _, pg_engine = env
    _configure(client, admin_token, group_prefix="agnes-")
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP")])
    body = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert (body["ok"], body["okta_user_id"]) == (True, "00u1")
    assert [(g["name"], g["mirrored"]) for g in body["groups"]] == [("agnes-finance", True), ("hr-all", False)]
    assert "group_source.test" in _actions(pg_engine)
    with pg_engine.connect() as conn:
        params = conn.execute(sa.text("SELECT params FROM audit_log WHERE action = 'group_source.test'")).scalar()
    assert ADMIN_EMAIL in str(params)


@pytest.mark.parametrize(
    "mutate, code, hint_part",
    [
        (lambda f: setattr(f, "granted_scopes", set()), "scope_not_granted", "okta.users.read"),
        (lambda f: setattr(f, "has_admin_role", False), "role_missing", "Admin roles"),
        (lambda f: f.users.pop("00u1"), "user_not_found", "login"),
    ],
)
def test_test_says_what_to_fix(env, mutate, code, hint_part):
    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    fake.add_user("00uA", "okta-admin@example.com")
    mutate(fake)
    body = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert (body["ok"], body["error_code"]) == (False, code)
    assert hint_part in body["hint"]


def test_enable_requires_a_passing_test(env):
    from app.auth.group_sources import okta_config

    client, admin_token, _, pg_engine = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00uA", "okta-admin@example.com")
    body = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["test"]
    assert (body["ok"], body["enabled"], body["error_code"]) == (False, False, "user_not_found")
    assert okta_config.load().enabled is False

    fake.add_user("00u1", ADMIN_EMAIL)
    body = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["test"]
    assert (body["ok"], body["enabled"]) == (True, True)
    assert okta_config.load().enabled is True
    assert "group_source.enable" in _actions(pg_engine)


def test_a_failed_retest_of_an_enabled_source_reports_it_still_on(env):
    from app.auth.group_sources import okta_config

    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    assert client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["enabled"] is True

    fake.fail_with = 500
    body = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert body["enabled"] is True
    assert (body["test"]["ok"], body["test"]["enabled"]) == (False, True)
    assert okta_config.load().enabled is True


def test_changing_domain_disables_the_source(env):
    from app.auth.group_sources import okta_config

    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token))
    assert okta_config.load().enabled is True
    assert _configure(client, admin_token, domain="other.okta.com").json()["enabled"] is False
    assert _configure(client, admin_token, domain="other.okta.com", group_prefix="x-").status_code == 200


def test_admin_group_is_validated_kept_cleared_and_leaves_the_source_on(env):
    client, admin_token, analyst_token, pg_engine = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token))

    assert _configure(client, admin_token, admin_group="Okta Admins").status_code == 422
    assert client.get(BASE, headers=_h(admin_token)).json()["admin_group"] == ""

    saved = _configure(client, admin_token, admin_group=" 00gADM ").json()
    assert (saved["admin_group"], saved["enabled"]) == ("00gADM", True)
    assert _configure(client, admin_token).json()["admin_group"] == "00gADM"
    assert _configure(client, admin_token, admin_group="").json()["admin_group"] == ""

    with pg_engine.connect() as conn:
        params = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'group_source.config_update' ORDER BY timestamp")
        ).fetchall()
    assert "00gADM" in str(params)
    resp = client.put(
        f"{BASE}/config",
        json={"domain": "acme.okta.com", "client_id": "0oaCLIENT", "admin_group": "00gADM"},
        headers=_h(analyst_token),
    )
    assert resp.status_code == 403


def test_test_reports_whether_the_admin_group_is_read(env):
    client, admin_token, _, _ = env
    _configure(client, admin_token, admin_group="00gADM")
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    fake.set_groups("00u1", [("00gADM", "agnes-admins", "OKTA_GROUP")])
    per_user = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()["admin_group"]
    assert (per_user["id"], per_user["name"], per_user["readable"], per_user["login_is_member"]) == (
        "00gADM",
        "agnes-admins",
        True,
        True,
    )

    _configure(client, admin_token, membership_mode="group", group_prefix="grp_sales_", admin_group="00gOUT")
    fake.group_names = {"00gA": "grp_sales_viewer", "00gOUT": "other_team"}
    fake.group_members = {"00gA": ["00u1"], "00gOUT": ["00u1"]}
    per_group = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()["admin_group"]
    assert (per_group["readable"], per_group["error_code"]) == (False, "admin_group_not_read")
    assert per_group["hint"]

    _configure(client, admin_token, membership_mode="group", group_prefix="grp_sales_", admin_group="00gA")
    found = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()["admin_group"]
    assert (found["name"], found["member_count"], found["readable"], found["login_is_member"]) == (
        "grp_sales_viewer",
        1,
        True,
        True,
    )


def test_rotating_the_key_disables_the_source(env):
    client, admin_token, _, _ = env
    _configure(client, admin_token)
    fake = _connect_fake(client, admin_token)
    fake.add_user("00u1", ADMIN_EMAIL)
    client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token))
    assert client.post(f"{BASE}/key", headers=_h(admin_token)).json()["enabled"] is False


def test_disable_removes_okta_memberships_only(env):
    from src.repositories import group_sync_state_repo, user_group_members_repo, user_groups_repo, users_repo

    client, admin_token, _, pg_engine = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    okta_group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    manual = user_groups_repo().ensure("Finance", created_by="admin1")
    repo = group_sync_state_repo()
    repo.apply_snapshot("u1", "okta_sync", [okta_group["id"]], repo.db_now(), "system:okta-sync")
    user_group_members_repo().add_member("u1", manual["id"], "admin", "admin1")

    resp = client.put(f"{BASE}/state", json={"enabled": False}, headers=_h(admin_token))
    assert resp.status_code == 200 and resp.json()["removed_memberships"] == 1
    rows = user_group_members_repo().list_groups_with_meta_for_user("u1")
    assert {(r["name"], r["source"]) for r in rows} == {("Finance", "admin")}
    assert user_groups_repo().get_by_name("okta:00g1") is not None
    assert "group_source.disable" in _actions(pg_engine)


def test_bindings_list_and_unlink(env):
    from src.repositories import group_sync_state_repo, users_repo

    client, admin_token, _, pg_engine = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    repo = group_sync_state_repo()
    repo.link("u1", "okta_sync", external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    repo.record("u1", "okta_sync", "conflict", applied=True)

    listed = client.get(f"{BASE}/bindings?only_conflicts=true", headers=_h(admin_token)).json()["bindings"]
    assert [(b["email"], b["external_id"], b["last_outcome"]) for b in listed] == [
        ("u1@example.com", "00u1", "conflict")
    ]
    assert client.delete(f"{BASE}/bindings/u1", headers=_h(admin_token)).status_code == 204
    assert client.delete(f"{BASE}/bindings/u-missing", headers=_h(admin_token)).status_code == 404
    assert repo.get("u1", "okta_sync")["external_id"] is None
    assert "group_source.binding_unlink" in _actions(pg_engine)


def test_okta_groups_are_read_only_in_the_access_api(env):
    from src.repositories import user_groups_repo

    client, admin_token, _, _ = env
    group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    resp = client.delete(f"/api/admin/groups/{group['id']}", headers=_h(admin_token))
    assert resp.status_code == 409 and "okta_managed_readonly" in resp.text


def test_duckdb_backend_answers_a_typed_501(tmp_path, monkeypatch):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    resp = client.get(BASE, headers=_h(admin_token))
    assert resp.status_code == 501 and resp.json()["error"] == "requires_postgres_backend"


def test_memberships_left_while_off_are_reported_and_removed_by_disable(env):
    from src.repositories import group_sync_state_repo, user_group_members_repo, user_groups_repo, users_repo

    client, admin_token, _, _ = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    okta_group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    repo = group_sync_state_repo()
    repo.apply_snapshot("u1", "okta_sync", [okta_group["id"]], repo.db_now(), "system:okta-sync")

    status = client.get(BASE, headers=_h(admin_token)).json()
    assert (status["enabled"], status["okta_memberships"]) == (False, 1)
    resp = client.put(f"{BASE}/state", json={"enabled": False}, headers=_h(admin_token))
    assert resp.status_code == 200 and resp.json()["removed_memberships"] == 1
    assert client.get(BASE, headers=_h(admin_token)).json()["okta_memberships"] == 0
    assert user_group_members_repo().list_groups_with_meta_for_user("u1") == []


def test_status_counts_accounts_that_are_not_eligible_and_per_user_problems(env):
    from src.repositories import group_sync_state_repo, users_repo

    client, admin_token, _, _ = env
    users_repo().create(id="u1", email="u1@example.com", name="U1")
    users_repo().create(id="u2", email="u2@example.com", name="U2")
    repo = group_sync_state_repo()
    repo.record("u1", "okta_sync", "not_eligible", applied=False)
    repo.record("u2", "okta_sync", "unavailable:binding_conflict", applied=False)
    status = client.get(BASE, headers=_h(admin_token)).json()
    assert (status["not_eligible_users"], status["per_user_problems"]) == (1, 1)
    assert status["last_failure_outcome"] is None
    listed = client.get(f"{BASE}/bindings?only_conflicts=true", headers=_h(admin_token)).json()["bindings"]
    assert [(b["email"], b["external_id"], b["last_outcome"]) for b in listed] == [
        ("u2@example.com", None, "unavailable:binding_conflict")
    ]
