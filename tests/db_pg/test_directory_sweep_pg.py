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
from src.directory.sync import PEOPLE_PERMISSIONS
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
    from app.auth.directory_sync import sweep
    from app.auth.group_sources import entra, entra_config, google_config, google_people, okta, okta_config, okta_keys
    from app.auth.group_sources.entra_client import GraphClient
    from app.auth.group_sources.google_client import GoogleDirectoryClient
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
    monkeypatch.setattr(
        google_people,
        "_build_client",
        lambda subject, key, base_url, credentials=None: GoogleDirectoryClient(
            subject, key, http=http, base_url=base_url, credentials=credentials
        ),
    )
    okta.reset_clients()
    google_people.reset_clients()
    sleeps: list[float] = []
    monkeypatch.setattr(sweep, "SLEEP", sleeps.append)
    yield World(client, token, mock, pg_engine, tmp_path, sleeps)
    entra.set_client_factory(None)
    okta.set_client_factory(None)
    okta.reset_clients()
    google_people.reset_clients()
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


def test_a_blank_account_reference_is_refused_not_ignored(world):
    world.sweep("entra")
    holder = world.scalar("SELECT id FROM directory_people LIMIT 1")
    blank = world.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"user_id": "   "}, headers=_auth(world.token)
    )
    assert blank.status_code == 404 and blank.json()["detail"]["error"] == "directory_user_not_found"


def test_a_provider_that_outlasts_the_budget_reports_a_timeout(world):
    world.mock.scenario("rate_limit", vendor="entra", params={"count": 1, "retry_after": 30})
    done = world.sweep("entra", budget_seconds=1.0)
    assert done["failed"] == 1 and done["timed_out"] is True


def test_a_leaver_is_marked_at_once_and_dropped_after_the_grace_period(world):
    world.sweep("entra")
    leaver = world.member("platform", 1)
    world.mock.scenario("terminate", params={"person": leaver.key, "mode": "disable"})
    done = world.sweep("entra")
    assert done["departed"] == 1
    actions = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert actions.count("directory.sweep") == 2 and actions.count("directory.departure") == 1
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
    world.sweep("entra")
    people = world.status("entra")["people"]
    assert people["state"] == "missing_permission"
    assert people["missing_permission"] == "User.Read.All"
    assert people["where_to_grant"] == PEOPLE_PERMISSIONS["entra"].where_to_grant
    assert people["without_it"] == 'No titles, managers, units or status changes from Entra; no "Only in Entra" list'
    assert "Groups and imports keep working." in people["summary"]
    assert "Authorization_RequestDenied" in people["provider_message"]
    assert world.status("entra")["groups"]["state"] == "ok"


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
        {"okta": {"rank": 1}},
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


def _lead(world, unit: str):
    return next(p for p in world.mock.world.members(unit) if p.title.endswith("Lead"))


def _person_id(world, email: str) -> str:
    return world.scalar("SELECT id FROM directory_people WHERE lower(primary_email) = :e", e=email)


def test_a_changed_email_keeps_the_person_their_edits_and_reports_and_the_old_address_becomes_an_alias(world):
    from src.repositories import directory_repo

    world.sweep("entra")
    lead = _lead(world, "platform")
    before = _person_id(world, lead.email)
    repo = directory_repo()
    repo.set_admin_edits(before, {"title": "Platform Chief"}, set_by="admin1")
    reports = [p for p in world.mock.world.members("platform") if p.manager == lead.key]
    old = lead.email

    world.mock.scenario("email_change", params={"person": lead.key})
    done = world.sweep("entra")
    new = lead.email
    assert new != old and done["renamed"] == 1 and done["created"] == 0

    assert _person_id(world, new) == before
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    assert (
        world.scalar(
            "SELECT count(*) FROM directory_identities WHERE person_id = :p AND kind = 'alias' AND lower(value) = :o",
            p=before,
            o=old,
        )
        == 1
    )
    assert world.visible(old) is None
    kept = world.visible(new)
    assert (kept["title"], kept["unit"]) == ("Platform Chief", "Platform")
    assert {world.visible(r.email)["manager_email"] for r in reports} == {new}
    card = world.client.get("/api/directory/person", params={"email": old}, headers=_auth(world.token))
    assert card.status_code == 200 and card.json()["email"] == new
    assert old in repo.aliases(before)


def test_a_manager_given_by_an_alias_address_still_links(world):
    lead = _lead(world, "platform")
    world.mock.scenario("alias_manager", params={"person": world.member("platform").key})
    world.sweep("google")
    reports = [p for p in world.mock.world.members("platform") if p.manager == lead.key]
    assert reports
    assert {world.visible(r.email)["manager_email"] for r in reports} == {lead.email}
    assert world.scalar("SELECT count(*) FROM directory_sync_rows WHERE manager_email LIKE '%lumenlabs.example'") == 0


def test_a_lower_ranked_source_never_gives_a_person_another_persons_address_as_an_alias(world):
    world.sweep("entra")
    world.sweep("okta")
    victim = world.member("platform", 2)
    owner = world.member("platform", 0)
    world.mock.scenario("duplicate_email", params={"person": victim.key, "other": owner.key})
    world.sweep("okta")
    taken = owner.email.lower()
    holders = world.rows(
        "SELECT person_id FROM directory_identities WHERE kind IN ('email', 'alias') AND lower(value) = :e", e=taken
    )
    assert [h["person_id"] for h in holders] == [_person_id(world, taken)]
    flagged = world.rows("SELECT reason FROM directory_unmatched WHERE source = 'sync:okta'")
    assert [f["reason"] for f in flagged] == ["email_taken"]


def test_two_records_with_one_email_wait_for_an_admin_until_linked_and_unlinked(world):
    world.mock.scenario(
        "duplicate_email", params={"person": world.member("platform", 2).key, "other": world.member("platform", 0).key}
    )
    done = world.sweep("entra")
    assert (done["read"], done["unmatched"]) == (65, 1)
    assert world.scalar("SELECT count(*) FROM directory_people") == 64

    listed = world.client.get("/api/admin/directory/unmatched", headers=_auth(world.token))
    assert listed.status_code == 200, listed.text
    item = listed.json()["data"][0]
    assert (item["reason"], item["provider"]) == ("duplicate_email", "entra")
    assert len(item["candidates"]) == 1
    assert world.status("entra")["counts"]["unmatched"] == 1
    holder = item["candidates"][0]["person_id"]

    linked = world.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"unmatched_id": item["id"]}, headers=_auth(world.token)
    )
    assert linked.status_code == 200, linked.text
    assert [r["external_id"] for r in linked.json()["linked"]] == [item["external_id"]]
    assert world.client.get("/api/admin/directory/unmatched", headers=_auth(world.token)).json()["data"] == []
    assert (
        world.scalar("SELECT count(*) FROM directory_identities WHERE kind = 'entra' AND person_id = :p", p=holder) == 2
    )

    original = world.scalar(
        "SELECT external_id FROM directory_sync_rows WHERE source = 'sync:entra' AND person_id = :p", p=holder
    )
    assert original and original != item["external_id"]
    gone = world.client.delete(
        f"/api/admin/directory/people/{holder}/link", params={"unmatched_id": item["id"]}, headers=_auth(world.token)
    )
    assert gone.status_code == 200 and gone.json()["linked"] == []
    assert (
        world.scalar(
            "SELECT external_id FROM directory_sync_rows WHERE source = 'sync:entra' AND person_id = :p", p=holder
        )
        == original
    )
    back = world.client.get("/api/admin/directory/unmatched", headers=_auth(world.token)).json()["data"]
    assert [r["id"] for r in back] == [item["id"]]
    again = world.client.delete(
        f"/api/admin/directory/people/{holder}/link", params={"unmatched_id": item["id"]}, headers=_auth(world.token)
    )
    assert again.status_code == 404 and again.json()["detail"]["error"] == "directory_link_not_found"


def test_accounts_link_aliases_change_and_departed_people_are_listed(world):
    world.sweep("entra")
    person = world.member("platform")
    base = f"/api/admin/directory/people/{person.email}"
    auth = _auth(world.token)

    linked = world.client.post(f"{base}/link", json={"user_id": "analyst@test.com"}, headers=auth)
    assert linked.status_code == 200, linked.text
    assert linked.json()["user_id"] == "analyst1" and "analyst@test.com" in linked.json()["aliases"]
    other = world.member("platform", 1)
    clash = world.client.post(
        f"/api/admin/directory/people/{other.email}/link", json={"user_id": "analyst1"}, headers=auth
    )
    assert (clash.status_code, clash.json()["detail"]["error"]) == (409, "directory_user_already_linked")
    missing = world.client.post(f"{base}/link", json={"user_id": "nobody"}, headers=auth)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "directory_user_not_found")
    assert world.client.post(f"{base}/link", json={}, headers=auth).status_code == 422
    assert world.client.delete(f"{base}/link", headers=auth).json()["user_id"] is None
    assert world.client.delete(f"{base}/link", headers=auth).status_code == 404

    added = world.client.post(f"{base}/aliases", json={"email": "Old.Name@lumen-labs.example"}, headers=auth)
    assert added.status_code == 200 and "old.name@lumen-labs.example" in added.json()["aliases"]
    taken = world.client.post(f"{base}/aliases", json={"email": other.email}, headers=auth)
    assert (taken.status_code, taken.json()["detail"]["error"]) == (409, "directory_alias_taken")
    assert world.client.post(f"{base}/aliases", json={"email": "not-an-address"}, headers=auth).status_code == 422
    read = world.client.get(base, headers=auth)
    assert read.status_code == 200 and "old.name@lumen-labs.example" in read.json()["aliases"]
    assert (
        read.json()["person_id"]
        == world.client.get(f"/api/admin/directory/people/{read.json()['person_id']}", headers=auth).json()["person_id"]
    )
    unknown = world.client.get("/api/admin/directory/people/nobody@nowhere.example", headers=auth)
    assert (unknown.status_code, unknown.json()["detail"]["error"]) == (404, "directory_person_not_found")
    removed = world.client.delete(f"{base}/aliases/old.name@lumen-labs.example", headers=auth)
    assert removed.status_code == 200 and "old.name@lumen-labs.example" not in removed.json()["aliases"]
    assert world.client.delete(f"{base}/aliases/old.name@lumen-labs.example", headers=auth).status_code == 404

    world.mock.scenario("terminate", params={"person": other.key, "mode": "disable"})
    for provider in ("entra", "okta", "google"):
        world.sweep(provider)
    departed = world.client.get("/api/admin/directory/departed", headers=auth).json()
    assert [(d["email"], d["past_grace"]) for d in departed["data"]] == [(other.email, False)]
    assert {p["source"] for p in departed["data"][0]["providers"]} == {"sync:entra", "sync:okta", "sync:google"}
    assert (
        world.client.get(
            "/api/admin/directory/unmatched", headers=_auth(create_access_token("analyst1", "analyst@test.com"))
        ).status_code
        == 403
    )


def test_a_photo_is_served_through_the_proxy_with_an_etag_and_okta_has_none(world, monkeypatch):
    from app.auth.directory_sync import photos

    photos.forget_all()
    world.sweep("entra")
    world.sweep("okta")
    person = world.member("platform")
    image = b"\x89PNG\r\n\x1a\n" + b"x" * 40
    calls: list[str] = []

    def fake(provider, external_id, email):
        calls.append(provider)
        return photos._checked(image, "image/png") if provider == "entra" else None

    monkeypatch.setattr(photos, "fetch", fake)
    url = f"/api/directory/people/{person.email}/photo"
    got = world.client.get(url, headers=_auth(world.token))
    assert (got.status_code, got.content, got.headers["content-type"]) == (200, image, "image/png")
    etag = got.headers["etag"]
    assert world.scalar(
        "SELECT photo_etag FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e", e=person.email
    )
    assert world.client.get(url, headers={**_auth(world.token), "If-None-Match": etag}).status_code == 304
    assert calls == ["entra"]
    assert (
        world.client.get("/api/directory/people/nobody@nowhere.example/photo", headers=_auth(world.token)).status_code
        == 404
    )

    photos.forget_all()
    asked: list[str] = []

    def nothing(provider, external_id, email):
        asked.append(provider)

    monkeypatch.setattr(photos, "fetch", nothing)
    for _ in range(3):
        assert world.client.get(url, headers=_auth(world.token)).status_code == 404
    assert asked == ["entra"]

    photos.forget_all()
    only_okta = world.mock.world.members("people")[0]
    monkeypatch.setattr(photos, "fetch", lambda *a: None)
    world.scalar(
        "DELETE FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e RETURNING 1", e=only_okta.email
    )
    missing = world.client.get(f"/api/directory/people/{only_okta.email}/photo", headers=_auth(world.token))
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "directory_photo_not_found")


def test_path_prefixed_base_urls_work_for_every_provider_and_a_link_to_another_host_is_refused(world, monkeypatch):
    import httpx

    from app.auth.group_sources import entra, google_people, okta
    from app.auth.group_sources.entra_client import GraphClient
    from app.auth.group_sources.google_client import GoogleDirectoryClient
    from app.auth.group_sources.okta_client import OktaClient

    mock = world.mock

    def route(request: httpx.Request) -> httpx.Response:
        segment, _, rest = request.url.path.lstrip("/").partition("/")
        headers = dict(request.headers)
        headers["x-mock-base"] = f"https://mocks.lumen-labs.example/{segment}"
        query = dict(request.url.params)
        status, out, body = mock.handle(segment, request.method, "/" + rest, query, headers, request.content)
        return httpx.Response(status, headers=out, content=body)

    http = httpx.Client(transport=httpx.MockTransport(route))
    entra.set_client_factory(lambda t, c, s: GraphClient(t, c, s, http=http))
    okta.set_client_factory(lambda d, c, k: OktaClient(d, c, k, http=http))
    monkeypatch.setattr(
        google_people,
        "_build_client",
        lambda subject, key, base_url, credentials=None: GoogleDirectoryClient(
            subject, key, http=http, base_url=base_url, credentials=credentials
        ),
    )
    okta.reset_clients()
    google_people.reset_clients()
    base = "https://mocks.lumen-labs.example"
    _write_settings(
        world.tmp_path,
        sources={
            name: {
                "kind": f"idp:{name}",
                "base_url": f"{base}/{name}",
                **({"login_url": f"{base}/entra"} if name == "entra" else {}),
            }
            for name in ("entra", "okta", "google")
        },
    )
    world.mock.scenario("paging")
    results = {name: world.sweep(name) for name in ("entra", "okta", "google")}
    assert {name: (r["read"], r["failed"]) for name, r in results.items()} == {
        "entra": (65, 0),
        "okta": (65, 0),
        "google": (65, 0),
    }
    assert world.scalar("SELECT count(*) FROM directory_people") == 65

    from urllib.parse import urlparse

    from app.auth.group_sources import okta_keys

    client = OktaClient("lumen.okta.example", "0oaLumen", okta_keys.generate_signing_key(), http=http)
    client.set_base_url(f"{base}/okta")
    assert client._same_endpoint(urlparse(f"{base}/okta/api/v1/users?after=x"), "/api/v1/users")
    for foreign in (
        f"{base}/other/api/v1/users",
        "https://evil.example/okta/api/v1/users",
        "http://mocks.lumen-labs.example/okta/api/v1/users",
    ):
        assert not client._same_endpoint(urlparse(foreign), "/api/v1/users")


def test_an_entra_delta_item_that_carries_only_the_upn_keeps_the_email_and_an_array_manager_sets_the_manager(world):
    world.sweep("entra")
    person = world.member("platform", 1)
    boss = world.mock.world.members("people")[0]
    held = person.email
    person.mail_override = person.email
    person.email = f"{person.local}.renamed@onmicrosoft.lumen-labs.example"
    world.mock.world.touch(person, fields=("upn",))
    world.mock.world.move_manager(person, boss)
    assert world.sweep("entra")["failed"] == 0
    assert world.scalar("SELECT count(*) FROM directory_people WHERE lower(primary_email) = :e", e=held) == 1
    assert (
        world.scalar("SELECT count(*) FROM directory_people WHERE lower(primary_email) = :e", e=person.email.lower())
        == 0
    )
    assert (
        world.scalar("SELECT manager_email FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e", e=held)
        == boss.email.lower()
    )
    assert world.scalar(
        "SELECT :a = ANY(aliases) FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e",
        a=person.email.lower(),
        e=held,
    )


def test_directory_settings_never_steer_the_sign_in_clients_and_a_delta_link_for_another_host_is_dropped(world):
    from app.auth.group_sources import entra, entra_config
    from app.auth.group_sources.entra_client import GRAPH_BASE, LOGIN_BASE, GraphClient

    assert GraphClient("t", "c", "s", http=None).endpoints() == (GRAPH_BASE, LOGIN_BASE)
    client = GraphClient("t", "c", "s", http=None)
    client.set_endpoints("https://graph.sovereign.example/x")
    assert client.endpoints() == ("https://graph.sovereign.example/x/v1.0", LOGIN_BASE)

    world.sweep("entra")
    _write_settings(world.tmp_path, sources={"entra": {"kind": "idp:entra", "base_url": "https://graph.other.example"}})
    cfg = entra_config.load()
    assert entra._client(cfg, "fake-entra-secret").endpoints() == (GRAPH_BASE, LOGIN_BASE)
    _write_settings(world.tmp_path)
    with world.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE org_sources SET sync_cursor = :c WHERE source = 'sync:entra'"),
            {"c": json.dumps({"delta": "https://evil.example/v1.0/users/delta?$deltatoken=x", "at": "2026-01-01"})},
        )
    result = world.sweep("entra")
    assert (result["read"], result["failed"]) == (65, 0)


def test_the_people_switch_gates_the_w3_admin_routes_even_while_the_directory_is_on(world):
    from app import instance_config

    (world.tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"features": {"people": False, "directory": True}})
    )
    instance_config._instance_config = None
    auth = _auth(world.token)
    refused = [
        world.client.get("/api/admin/directory/unmatched", headers=auth),
        world.client.get("/api/admin/directory/departed", headers=auth),
        world.client.get("/api/admin/directory/people/ada@lumen-labs.example", headers=auth),
        world.client.post(
            "/api/admin/directory/people/ada@lumen-labs.example/aliases", headers=auth, json={"email": "a@b.example"}
        ),
    ]
    assert [(r.status_code, r.json()["detail"]["error"]) for r in refused] == [(409, "people_disabled")] * 4


def test_a_photo_the_vendor_refuses_with_429_is_not_remembered_as_no_photo(world, monkeypatch):
    from app.auth.directory_sync import photos

    photos.forget_all()
    world.sweep("entra")
    person = world.member("platform")
    url = f"/api/directory/people/{person.email}/photo"

    def throttled(provider, external_id, email):
        raise photos.Unavailable("rate_limited")

    monkeypatch.setattr(photos, "fetch", throttled)
    refused = world.client.get(url, headers=_auth(world.token))
    assert (refused.status_code, refused.headers["cache-control"]) == (404, "no-store")
    assert world.scalar("SELECT count(*) FROM directory_photos") == 0

    photos.forget_all()
    image = b"\x89PNG\r\n\x1a\n" + b"y" * 40
    monkeypatch.setattr(photos, "fetch", lambda *a: photos._checked(image, "image/png"))
    assert world.client.get(url, headers=_auth(world.token)).content == image
    monkeypatch.setattr(photos, "fetch", throttled)
    assert world.client.get(url, headers=_auth(world.token)).content == image

    photos.forget_all()
    taken = [photos._slots.acquire(blocking=False) for _ in range(photos.MAX_FETCHES)]
    try:
        busy = world.client.get(url, headers=_auth(world.token))
        assert (busy.status_code, busy.headers["cache-control"]) == (404, "no-store")
    finally:
        for _ in filter(None, taken):
            photos._slots.release()


def test_two_sources_that_disagree_on_a_paired_persons_email_never_rename_them(world):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    repo = directory_repo()
    entra = ListedUser(external_id="oid-1", email="ada.high@lumen-labs.example", name="Ada")
    okta = ListedUser(
        external_id="00uOne",
        email="ada.low@lumen-labs.example",
        name="Ada",
        aliases=("ada.high@lumen-labs.example",),
    )
    for _ in range(2):
        repo.apply_listed("sync:entra", [entra])
        repo.apply_listed("sync:okta", [okta])
        assert world.scalar("SELECT count(*) FROM directory_people") == 1
        assert world.scalar("SELECT primary_email FROM directory_people") == "ada.high@lumen-labs.example"
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE value = 'ada.low@lumen-labs.example'") == 1


def test_an_import_only_person_has_no_photo_on_the_reporting_lines(world):
    world.sweep("entra")
    nodes = world.client.get("/api/directory/reporting-lines", headers=_auth(world.token), params={"depth": 1}).json()[
        "nodes"
    ]
    assert nodes and all(n["has_photo"] is True for n in nodes if n["kind"] == "person" and n["email"])
    with world.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM directory_sync_rows"))
    nodes = world.client.get("/api/directory/reporting-lines", headers=_auth(world.token), params={"depth": 1}).json()[
        "nodes"
    ]
    assert nodes and not any(n["has_photo"] for n in nodes)


def test_a_deleted_top_source_no_longer_pins_the_primary_email(world):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    repo = directory_repo()
    repo.apply_listed("sync:entra", [ListedUser(external_id="oid-1", email="ada@lumen-labs.example", name="Ada")])
    repo.apply_listed("sync:okta", [ListedUser(external_id="00uOne", email="ada@lumen-labs.example", name="Ada")])
    repo.apply_listed(
        "sync:entra",
        [ListedUser(external_id="oid-1", present=frozenset({"status"}), account_status="deleted", removed="deleted")],
    )
    repo.apply_listed("sync:okta", [ListedUser(external_id="00uOne", email="ada.new@lumen-labs.example", name="Ada")])
    assert world.scalar("SELECT primary_email FROM directory_people") == "ada.new@lumen-labs.example"


def test_entra_reads_everyone_once_a_day_and_a_partial_items_aliases_leave_out_the_primary_address(world):
    world.sweep("entra")
    assert world.sweep("entra")["full"] is False
    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE org_sources SET sync_cursor = (jsonb_set(sync_cursor::jsonb, '{full_at}', "
                "to_jsonb((now() - interval '25 hours')::text)))::text WHERE source = 'sync:entra'"
            )
        )
    assert world.sweep("entra")["full"] is True

    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    person = world.member("platform")
    directory_repo().apply_listed(
        "sync:entra",
        [
            ListedUser(
                external_id=world.scalar(
                    "SELECT external_id FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e",
                    e=person.email.lower(),
                ),
                present=frozenset({"aliases_add"}),
                aliases=(person.email.lower(), "other.name@lumen-labs.example"),
            )
        ],
    )
    aliases = world.scalar(
        "SELECT aliases FROM directory_sync_rows WHERE source = 'sync:entra' AND email = :e", e=person.email.lower()
    )
    assert "other.name@lumen-labs.example" in aliases and person.email.lower() not in aliases


def test_the_photo_route_calls_no_provider_while_directory_sync_is_off(world, monkeypatch):
    from app.auth.directory_sync import photos

    world.sweep("entra")
    person = world.member("platform")
    _write_settings(world.tmp_path, sync=False)

    def never(*args):
        raise AssertionError("a provider was called")

    monkeypatch.setattr(photos, "fetch", never)
    photos.forget_all()
    got = world.client.get(f"/api/directory/people/{person.email}/photo", headers=_auth(world.token))
    assert (got.status_code, got.json()["detail"]["error"]) == (404, "directory_photo_not_found")


def test_a_no_photo_mark_lasts_a_day_and_ends_when_google_reports_a_different_photo(world):
    from src.directory.sync import PHOTO_MISSING_SECONDS, ListedUser
    from src.repositories import directory_repo

    repo = directory_repo()
    email = "ada@lumen-labs.example"
    repo.apply_listed("sync:google", [ListedUser(external_id="g-1", email=email, name="Ada", photo_etag="one")])
    person = world.scalar("SELECT person_id FROM directory_sync_rows WHERE source = 'sync:google'")
    repo.photo_store(person, "google", etag=None, content_type=None, content=None)
    with world.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE directory_photos SET fetched_at = now() - interval '5 hours' WHERE person_id = :p"),
            {"p": person},
        )
    assert repo.photo_possible([email], PHOTO_MISSING_SECONDS) == set()
    repo.apply_listed("sync:google", [ListedUser(external_id="g-1", email=email, name="Ada", photo_etag="one")])
    assert repo.photo_possible([email], PHOTO_MISSING_SECONDS) == set()
    repo.apply_listed("sync:google", [ListedUser(external_id="g-1", email=email, name="Ada", photo_etag="two")])
    assert repo.photo_possible([email], PHOTO_MISSING_SECONDS) == {email}
