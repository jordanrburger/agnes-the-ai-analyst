from __future__ import annotations

import json

import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from app.auth.jwt import create_access_token
from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client
from tests._fake_graph import CLIENT_ID, TENANT_ID

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

SYNC = "/api/admin/directory/sync"
OKTA_HOST = "lumen.okta.example"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _write_settings(tmp_path, *, grace: int = 30, sources: dict | None = None, sync: bool = True) -> None:
    from app import instance_config

    directory: dict = {"sync": {"enabled": sync, "departure_grace_days": grace}}
    if sources:
        directory["sources"] = sources
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "features": {"people": True, "google_group_source": True},
                "directory": directory,
                "group_sources": {
                    "entra": {"enabled": True, "tenant_id": TENANT_ID, "client_id": CLIENT_ID},
                    "okta": {"enabled": True, "domain": OKTA_HOST, "client_id": "0oaLumen"},
                    "google": {"enabled": True, "subject": "admin@lumen-labs.example"},
                },
            }
        )
    )
    instance_config._instance_config = None


def _google_key() -> str:
    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        .decode()
    )
    return json.dumps(
        {
            "type": "service_account",
            "client_email": "sweep@lumen-labs.iam.gserviceaccount.example",
            "private_key": pem,
            "token_uri": "https://oauth2.googleapis.com/token",
            "project_id": "lumen",
            "private_key_id": "k1",
        }
    )


class World:
    def __init__(self, client, token, mock, engine, tmp_path, sleeps):
        self.client, self.token, self.mock, self.engine, self.tmp_path, self.sleeps = (
            client,
            token,
            mock,
            engine,
            tmp_path,
            sleeps,
        )

    def sweep(self, provider: str, **kwargs) -> dict:
        from app.auth.directory_sync import sweep

        return sweep.sweep_provider(provider, **kwargs)

    def scalar(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).scalar()

    def rows(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).mappings().all()

    def person(self, key: str):
        return self.mock.world.people[key]

    def member(self, unit: str, index: int = 0):
        return [p for p in self.mock.world.members(unit) if not p.title.endswith("Lead")][index]

    def visible(self, email: str):
        rows = self.rows("SELECT * FROM user_org_attributes WHERE email = :e", e=email)
        return rows[0] if rows else None

    def status(self, provider: str) -> dict:
        r = self.client.get(SYNC, headers=_auth(self.token))
        assert r.status_code == 200, r.text
        return next(p for p in r.json()["providers"] if p["provider"] == provider)


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    from app.auth import group_resync
    from app.auth.directory_sync import google as directory_google
    from app.auth.directory_sync import okta as directory_okta
    from app.auth.directory_sync import sweep
    from app.auth.group_sources import entra, entra_config, google_config, okta, okta_config, okta_keys
    from app.auth.group_sources.entra_client import GraphClient
    from app.auth.group_sources.okta_client import OktaClient
    from src.repositories import system_secrets_repo

    group_resync._reset_for_tests()
    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _write_settings(tmp_path)
    mock = Mock(control_secret="x")
    http = mock_client(mock, hosts={OKTA_HOST: "okta"})
    secrets_repo = system_secrets_repo()
    secrets_repo.upsert(entra_config.VAULT_KEY, "fake-entra-secret")
    secrets_repo.upsert(okta_config.VAULT_KEY, okta_keys.generate_signing_key())
    secrets_repo.upsert(google_config.VAULT_KEY, _google_key())
    entra.set_client_factory(lambda t, c, s: GraphClient(t, c, s, http=http))
    okta.set_client_factory(lambda d, c, k: OktaClient(d, c, k, http=http))
    directory_google.set_http_factory(lambda: http)
    directory_okta.reset_clients()
    sleeps: list[float] = []
    monkeypatch.setattr(sweep, "SLEEP", sleeps.append)
    yield World(client, token, mock, pg_engine, tmp_path, sleeps)
    entra.set_client_factory(None)
    okta.set_client_factory(None)
    directory_google.set_http_factory(None)
    directory_okta.reset_clients()
    group_resync._reset_for_tests()


def test_paging_reads_everyone_once_across_all_three_providers(world):
    world.mock.scenario("paging")
    first = world.sweep("entra")
    assert (first["read"], first["failed"], first["full"]) == (65, 0, True)
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE kind = 'entra'") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes WHERE manager_email IS NOT NULL") == 64
    again = world.sweep("entra")
    assert (again["read"], again["full"]) == (0, False)

    okta = world.sweep("okta")
    google = world.sweep("google")
    assert (okta["read"], google["read"]) == (65, 65)
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    assert world.scalar("SELECT count(*) FROM directory_sync_rows") == 195
    assert world.scalar("SELECT count(*) FROM directory_unmatched") == 0
    entra = world.status("entra")
    assert entra["last_sweep_at"] is not None and entra["cursor_age_seconds"] >= 0
    assert (entra["counts"]["people"], entra["counts"]["departures_pending"], entra["interval_minutes"]) == (65, 0, 60)
    assert world.status("google")["interval_minutes"] == 360


def test_delta_reads_only_the_change_and_an_expired_token_falls_back_to_a_full_read(world):
    world.sweep("entra")
    person = world.member("platform")
    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    changed = world.sweep("entra")
    assert (changed["read"], changed["updated"], changed["full"]) == (1, 1, False)
    assert world.visible(person.email)["title"] == "Staff Engineer"

    world.mock.scenario("delta_expired", vendor="entra")
    world.mock.scenario("delta", params={"person": person.key, "title": "Principal Engineer"})
    expired = world.sweep("entra")
    assert (expired["full"], expired["read"], expired["failed"]) == (True, 65, 0)
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 65
    assert world.visible(person.email)["title"] == "Principal Engineer"


def test_a_replayed_change_applies_once(world):
    world.sweep("entra")
    person = world.member("platform")
    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    assert world.sweep("entra")["updated"] == 1
    world.mock.scenario("replay")
    replayed = world.sweep("entra")
    assert (replayed["read"], replayed["updated"]) == (1, 0)
    assert world.scalar("SELECT count(*) FROM directory_people") == 65


def test_a_rate_limit_is_waited_out_with_the_advised_delay(world):
    world.mock.scenario("rate_limit", vendor="entra", params={"count": 2, "retry_after": 3})
    done = world.sweep("entra")
    assert (done["read"], done["failed"]) == (65, 0)
    assert world.sleeps == [3.0, 3.0]
    world.sleeps.clear()
    world.mock.scenario("rate_limit", vendor="okta", params={"count": 1, "retry_after": 4})
    assert world.sweep("okta")["failed"] == 0
    assert len(world.sleeps) == 1 and 0 < world.sleeps[0] <= 4.0
    world.sleeps.clear()
    world.mock.scenario("rate_limit", vendor="google", params={"count": 1, "variant": "quota"})
    assert world.sweep("google")["failed"] == 0
    assert 1.0 <= world.sleeps[0] < 2.0


def test_a_leaver_is_marked_at_once_and_dropped_after_the_grace_period(world):
    world.sweep("entra")
    leaver = world.member("platform", 1)
    world.mock.scenario("terminate", params={"person": leaver.key, "mode": "disable"})
    done = world.sweep("entra")
    assert done["departed"] == 1
    person = world.rows(
        "SELECT status, departed_at FROM directory_people WHERE lower(primary_email) = :e", e=leaver.email
    )[0]
    assert person["status"] == "departed" and person["departed_at"] is not None
    row = world.rows("SELECT account_status, stale_since FROM directory_sync_rows WHERE email = :e", e=leaver.email)[0]
    assert row["account_status"] == "disabled" and row["stale_since"] is not None
    assert world.visible(leaver.email) is not None
    assert world.status("entra")["counts"]["departures_pending"] == 1
    card = world.client.get("/api/directory/person", params={"email": leaver.email}, headers=_auth(world.token)).json()
    assert (card["status"], card["not_reported_by"]) == ("not_reported", "Microsoft Entra ID")

    _write_settings(world.tmp_path, grace=0)
    world.sweep("entra")
    assert world.visible(leaver.email) is None
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 64
    assert world.scalar("SELECT count(*) FROM directory_sync_rows WHERE email = :e", e=leaver.email) == 1
    assert world.scalar("SELECT count(*) FROM directory_people WHERE lower(primary_email) = :e", e=leaver.email) == 1
    assert world.status("entra")["counts"]["departures_pending"] == 0


def test_every_kind_of_leaver_counts_and_an_okta_suspension_does_not(world):
    for provider in ("entra", "okta", "google"):
        world.sweep(provider)
    soft, hard, disabled, away = (world.member("platform", i) for i in range(4))
    world.mock.scenario("terminate", params={"person": soft.key, "mode": "soft_delete"})
    world.mock.scenario("terminate", params={"person": hard.key, "mode": "hard_delete"})
    world.mock.scenario("suspend", params={"person": away.key})
    world.mock.scenario("terminate", params={"person": disabled.key, "mode": "disable"})

    world.sweep("entra")
    world.sweep("okta", force_full=True)
    world.sweep("google")

    def state(person):
        return world.rows("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=person.email)[0][
            "status"
        ]

    assert state(soft) == "departed"
    assert state(hard) == "departed"
    assert state(disabled) == "departed"
    assert state(away) == "active"
    assert (
        world.rows(
            "SELECT account_status FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e", e=soft.email
        )[0]["account_status"]
        == "deleted"
    )
    assert (
        world.rows(
            "SELECT account_status FROM directory_sync_rows WHERE source = 'sync:okta' AND email = :e", e=away.email
        )[0]["account_status"]
        == "suspended"
    )
    assert (
        world.rows(
            "SELECT account_status FROM directory_sync_rows WHERE source = 'sync:google' AND email = :e",
            e=disabled.email,
        )[0]["account_status"]
        == "suspended"
    )
    assert world.visible(away.email) is not None


def test_a_renamed_unit_and_a_new_manager_follow_the_provider(world):
    world.sweep("entra")
    member = world.member("applications")
    old_manager = member.manager
    world.mock.scenario("unit_rename")
    world.mock.scenario("manager_change", params={"person": member.key, "manager": "lumen-001"})
    done = world.sweep("entra")
    assert done["failed"] == 0 and done["updated"] >= 1
    platform = world.member("platform")
    assert world.visible(platform.email)["unit"] == "Platform Engineering"
    assert world.visible(member.email)["manager_email"] == world.person("lumen-001").email
    assert old_manager != "lumen-001"


def test_a_missing_permission_is_named_in_the_providers_words(world):
    world.mock.scenario("bad_permission", vendor="entra")
    failed = world.sweep("entra")
    assert failed["failed"] == 1 and failed["read"] == 0
    status = world.status("entra")
    assert status["last_error"] == "permission_missing"
    assert "Authorization_RequestDenied" in status["last_error_message"]
    assert status["missing_scope"] == "User.Read.All"


def test_a_sweep_fills_only_what_an_import_and_an_admin_edit_leave_empty(world):
    from src.repositories import directory_repo

    person = world.member("platform")
    imported = world.client.put(
        "/api/admin/directory/sources/hr",
        json={
            "generated_at": "2026-11-07T08:00:00Z",
            "rows": [{"email": person.email, "unit_path": ["Engineering", "Delivery"]}],
        },
        headers=_auth(world.token),
    )
    assert imported.status_code == 200, imported.text
    world.sweep("entra")
    row = world.visible(person.email)
    assert (row["source"], row["title"], row["unit"]) == ("hr", person.title, "Delivery")
    assert row["filled_from"]["title"] == "sync:entra"

    repo = directory_repo()
    repo.set_admin_edits(repo.ensure_person(person.email), {"title": "Chief Plumber"}, set_by="admin1")
    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    world.sweep("entra")
    assert world.visible(person.email)["title"] == "Chief Plumber"
    assert world.status("entra")["counts"]["shadowed"] >= 1


def test_run_now_sweeps_every_provider_or_rereads_one_person(world):
    run = lambda body: world.client.post(f"{SYNC}/run", json=body, headers=_auth(world.token))  # noqa: E731

    body = run({}).json()
    assert [p["provider"] for p in body["providers"]] == ["entra", "okta", "google"]
    assert [(p["read"], p["failed"]) for p in body["providers"]] == [(65, 0)] * 3
    assert body["timed_out"] is False

    person = world.member("platform")
    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    one = run({"email": person.email.upper(), "provider": "entra"}).json()["providers"][0]
    assert (one["read"], one["updated"]) == (1, 1)
    gone = world.member("platform", 1)
    world.mock.scenario("terminate", params={"person": gone.key, "mode": "hard_delete"})
    reread = run({"email": gone.email, "provider": "okta"}).json()["providers"][0]
    assert reread["gone"] == 1
    assert (
        world.rows(
            "SELECT account_status FROM directory_sync_rows WHERE source = 'sync:okta' AND email = :e", e=gone.email
        )[0]["account_status"]
        == "deleted"
    )
    assert run({"email": "stranger@nowhere.example"}).status_code == 404
    assert run({"provider": "ldap"}).status_code == 422


def test_the_setting_gates_sync_and_a_request_never_schedules_a_directory_read(world):
    from app.api.mcp.foundation_tools import feature_hidden_tool_names
    from app.auth import group_resync

    analyst = create_access_token("analyst1", "analyst@test.com")
    tools = {"admin_directory_sync_status", "admin_directory_sync_run"}
    assert not [name for name in group_resync._sources() if name.startswith("directory_sync")]
    assert tools.isdisjoint(feature_hidden_tool_names())
    for settings, error in (({"sync": False}, "directory_sync_off"), ({}, None)):
        _write_settings(world.tmp_path, **settings)
        if error is None:
            assert world.client.get(SYNC, headers=_auth(world.token)).status_code == 200
            continue
        assert world.client.get(SYNC, headers=_auth(analyst)).status_code == 403
        refused = [
            world.client.get(SYNC, headers=_auth(world.token)),
            world.client.post(f"{SYNC}/run", headers=_auth(world.token)),
        ]
        assert [(r.status_code, r.json()["detail"]["error"]) for r in refused] == [(409, error)] * 2
    from app import instance_config

    (world.tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": {"people": False}}))
    instance_config._instance_config = None
    refused = world.client.get(SYNC, headers=_auth(world.token))
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "people_disabled")
    assert tools <= feature_hidden_tool_names()


def test_the_job_sweeps_only_what_is_due_and_stays_idle_when_the_setting_is_off(world):
    from app.worker.kinds_directory_sweep import run_directory_sweep

    first = run_directory_sweep({})
    assert sorted(first["providers"]) == ["entra", "google", "okta"]
    assert run_directory_sweep({})["providers"] == {}
    _write_settings(world.tmp_path, sources={"okta": {"kind": "idp:okta", "interval_minutes": 5}})
    with world.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE org_sources SET last_sweep_at = now() - interval '10 minutes' WHERE source = 'sync:okta'")
        )
    assert sorted(run_directory_sweep({})["providers"]) == ["okta"]
    _write_settings(world.tmp_path, sync=False)
    assert run_directory_sweep({}) == {"skipped": "directory_sync_off"}


def test_a_base_url_with_a_path_prefix_works_and_a_bad_one_is_refused_at_save_time(world):
    from app.api import admin as admin_api

    refused = [
        {"entra": {"base_url": "http://graph.example"}},
        {"entra": {"base_url": "https://user:pw@graph.example"}},
        {"okta": {"base_url": "https://okta.example/x?y=1"}},
        {"ldap": {}},
        {"google": {"interval_minutes": 1}},
    ]
    for sources in refused:
        with pytest.raises(admin_api.HTTPException) as caught:
            admin_api._validate_directory_sources({}, {"directory": {"sources": sources}})
        assert caught.value.detail["error"] == "directory_source_invalid"
    admin_api._validate_directory_sources(
        {}, {"directory": {"sources": {"okta": {"kind": "idp:okta", "base_url": "https://mocks.example/okta"}}}}
    )
