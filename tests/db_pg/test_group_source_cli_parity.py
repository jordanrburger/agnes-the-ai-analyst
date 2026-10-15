from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from tests._cli import CliRunner
from tests._fake_okta import FakeOkta
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.test_cli_api_parity import _patch_cli_to_testclient

BASE = "/api/admin/group-sources/okta"


@pytest.fixture
def cli(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.admin_group_source"], client, admin_token)
    from cli.main import app as cli_app

    yield CliRunner(), cli_app, client, admin_token
    from app.auth.group_sources import okta

    okta.set_client_factory(None)


def _run(cli, *args, **kwargs):
    runner, cli_app, _, _ = cli
    return runner.invoke(cli_app, ["admin", "group-source", "okta", *args], **kwargs)


def _api(cli, method: str, path: str = ""):
    _, _, client, admin_token = cli
    return client.request(method, f"{BASE}{path}", headers={"Authorization": f"Bearer {admin_token}"})


def test_set_then_status_matches_the_api(cli):
    result = _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT", "--group-prefix", "agnes-")
    assert result.exit_code == 0, result.output
    from_cli = json.loads(_run(cli, "status", "--json").output)
    from_api = _api(cli, "GET").json()
    assert from_cli == from_api
    assert (from_api["domain"], from_api["client_id"], from_api["group_prefix"]) == (
        "acme.okta.com",
        "0oaCLIENT",
        "agnes-",
    )


def test_set_keeps_values_that_were_not_passed(cli):
    _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT", "--group-prefix", "agnes-")
    _run(cli, "set", "--group-prefix", "team-")
    body = _api(cli, "GET").json()
    assert (body["domain"], body["client_id"], body["group_prefix"]) == ("acme.okta.com", "0oaCLIENT", "team-")


def test_admin_group_is_set_shown_tested_and_cleared(cli):
    from app.auth.group_sources import okta
    from app.auth.group_sources.okta_client import OktaClient

    _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT")
    assert "Admin group:    (none)" in _run(cli, "status").output
    assert _run(cli, "set", "--admin-group", "Okta Admins").exit_code == 1
    assert _run(cli, "set", "--admin-group", "00gADM").exit_code == 0
    assert "Admin group:    00gADM" in _run(cli, "status").output
    assert _api(cli, "GET").json()["admin_group"] == "00gADM"

    _run(cli, "new-key", "--yes")
    fake = FakeOkta(public_jwk=_api(cli, "GET").json()["public_jwk"])
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    fake.add_user("00u1", "admin@test.com")
    fake.set_groups("00u1", [("00gADM", "agnes-admins", "OKTA_GROUP")])
    tested = _run(cli, "test")
    assert tested.exit_code == 0, tested.output
    assert "Admin group: agnes-admins  [00gADM]; admin@test.com is a member" in tested.output

    assert _run(cli, "set", "--admin-group", "").exit_code == 0
    assert _api(cli, "GET").json()["admin_group"] == ""


def test_set_domain_before_the_client_id_exists(cli):
    first = _run(cli, "set", "--domain", "acme.okta.com")
    assert first.exit_code == 0, first.output
    assert (_api(cli, "GET").json()["domain"], _api(cli, "GET").json()["client_id"]) == ("acme.okta.com", "")
    second = _run(cli, "set", "--client-id", "0oaCLIENT")
    assert second.exit_code == 0, second.output
    body = _api(cli, "GET").json()
    assert (body["domain"], body["client_id"], body["enabled"]) == ("acme.okta.com", "0oaCLIENT", False)


def test_new_key_prints_the_request_for_it_and_never_the_signing_key(cli):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    result = _run(cli, "new-key", "--yes")
    assert result.exit_code == 0, result.output
    assert "Create App Integration" in result.output and '"kid"' in result.output
    assert system_secrets_repo().get(okta_config.VAULT_KEY).splitlines()[1] not in result.output


def test_test_and_enable_follow_the_connection(cli):
    from app.auth.group_sources import okta
    from app.auth.group_sources.okta_client import OktaClient

    _run(cli, "set", "--domain", "acme.okta.com", "--client-id", "0oaCLIENT")
    _run(cli, "new-key", "--yes")
    fake = FakeOkta(public_jwk=_api(cli, "GET").json()["public_jwk"])
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    fake.add_user("00uA", "okta-admin@example.com")

    failed = _run(cli, "enable")
    assert failed.exit_code == 1 and "No Okta user has this login" in failed.output
    assert _api(cli, "GET").json()["enabled"] is False

    fake.add_user("00u1", "admin@test.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP")])
    tested = _run(cli, "test")
    assert tested.exit_code == 0 and "agnes-finance" in tested.output
    assert _run(cli, "enable").exit_code == 0
    assert _api(cli, "GET").json()["enabled"] is True


def test_disable_asks_before_removing_memberships(cli):
    declined = _run(cli, "disable", input="n\n")
    assert declined.exit_code != 0
    confirmed = _run(cli, "disable", "--yes")
    assert confirmed.exit_code == 0 and "Removed 0" in confirmed.output


def test_bindings_and_unlink(cli):
    from src.repositories import group_sync_state_repo, users_repo

    users_repo().create(id="u1", email="u1@example.com", name="U1")
    repo = group_sync_state_repo()
    repo.link("u1", "okta_sync", external_id="00u1", external_tenant="acme.okta.com", login_at_link="u1@example.com")
    listed = _run(cli, "bindings")
    assert listed.exit_code == 0 and "u1@example.com" in listed.output and "00u1" in listed.output
    assert _run(cli, "unlink", "u1", "--yes").exit_code == 0
    assert repo.get("u1", "okta_sync")["external_id"] is None
    assert _run(cli, "unlink", "u-missing", "--yes").exit_code == 1


def test_status_reports_memberships_left_while_off_and_accounts_not_eligible(cli):
    from src.repositories import group_sync_state_repo, user_groups_repo, users_repo

    users_repo().create(id="u1", email="u1@example.com", name="U1")
    users_repo().create(id="u2", email="u2@example.com", name="U2")
    group = user_groups_repo().ensure("okta:00g1", description="agnes-finance", created_by="system:okta-sync")
    repo = group_sync_state_repo()
    repo.apply_snapshot("u1", "okta_sync", [group["id"]], repo.db_now(), "system:okta-sync")
    repo.record("u2", "okta_sync", "not_eligible", applied=False)
    result = _run(cli, "status")
    assert result.exit_code == 0, result.output
    assert "Memberships:    1" in result.output
    assert "1 memberships from Okta remain" in result.output
    assert "1 accounts get no Okta groups" in result.output
    assert _run(cli, "disable", "--yes").exit_code == 0
    assert "Memberships:    0" in _run(cli, "status").output


def test_entra_admin_group_is_set_shown_tested_and_cleared(cli):
    from app.auth.group_sources import entra
    from app.auth.group_sources.entra_client import GraphClient
    from tests._fake_graph import CLIENT_ID, TENANT_ID, FakeGraph

    runner, cli_app, client, admin_token = cli
    group = "99999999-8888-7777-6666-555555555555"

    def run_entra(*args):
        return runner.invoke(cli_app, ["admin", "group-source", "entra", *args])

    def status():
        return client.get("/api/admin/group-sources/entra", headers={"Authorization": f"Bearer {admin_token}"}).json()

    assert run_entra("set", "--tenant-id", TENANT_ID, "--client-id", CLIENT_ID).exit_code == 0
    assert "Admin group:    (none)" in run_entra("status").output
    assert run_entra("set", "--admin-group", "Agnes admins").exit_code == 1
    assert run_entra("set", "--admin-group", group).exit_code == 0
    assert f"Admin group:    {group}" in run_entra("status").output
    assert status()["admin_group"] == group

    fake = FakeGraph()
    fake.add_user("oid-admin", "admin@test.com")
    fake.set_groups("oid-admin", [(group, "", "Agnes admins")])
    entra.set_client_factory(lambda tenant, cid, secret: GraphClient(tenant, cid, secret, http=fake.client()))
    client.put(
        "/api/admin/group-sources/entra/client-secret",
        json={"value": fake.client_secret},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    tested = run_entra("test")
    assert tested.exit_code == 0, tested.output
    assert f"Admin group: Agnes admins  [{group}]; admin@test.com is a member" in tested.output

    assert run_entra("set", "--admin-group", "").exit_code == 0
    assert status()["admin_group"] == ""
    entra.set_client_factory(None)
