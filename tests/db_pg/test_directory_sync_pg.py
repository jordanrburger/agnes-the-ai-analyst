from __future__ import annotations

import httpx
import pytest
import yaml
from cryptography.fernet import Fernet

from app.auth.jwt import create_access_token
from tests._fake_graph import CLIENT_ID, TENANT_ID, FakeGraph

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

SYNC = "/api/admin/directory/sync"
CLOCK = "directory_sync:entra"
RUN_KEYS = {
    "provider",
    "skipped",
    "read",
    "updated",
    "unchanged",
    "gone",
    "failed",
    "not_eligible",
    "remaining",
    "blocked",
    "recently_read",
    "missing_scope",
    "message",
}


class GraphWithoutUserRead(FakeGraph):
    def _api(self, request: httpx.Request) -> httpx.Response:
        if "$expand" in request.url.params:
            return httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied"}})
        return super()._api(request)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _set_switches(tmp_path, *, people: bool = True, sync: bool = True) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "features": {"people": people},
                "directory": {"sync": {"enabled": sync}},
                "group_sources": {"entra": {"enabled": True, "tenant_id": TENANT_ID, "client_id": CLIENT_ID}},
            }
        )
    )
    instance_config._instance_config = None


@pytest.fixture
def fake_cls():
    return FakeGraph


@pytest.fixture
def setup(tmp_path, monkeypatch, pg_engine, fake_cls):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)
    monkeypatch.setattr("src.directory.sync.SYNC_RELEASED", True)
    from app.auth import group_resync
    from app.auth.group_sources import entra, entra_config
    from app.auth.group_sources.entra_client import GraphClient
    from src.repositories import group_sync_state_repo, system_secrets_repo

    group_resync._reset_for_tests()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _set_switches(tmp_path)
    fake = fake_cls()
    system_secrets_repo().upsert(entra_config.VAULT_KEY, fake.client_secret)
    entra.set_client_factory(lambda t, c, s: GraphClient(t, c, s, http=fake.client()))
    group_sync_state_repo().link(
        "analyst1", entra.SOURCE, external_id="oid-analyst", external_tenant=TENANT_ID, login_at_link="analyst@test.com"
    )
    fake.add_user("oid-analyst", "analyst@test.com")
    fake.users["oid-analyst"].update(
        {
            "displayName": "Ana Lytik",
            "jobTitle": "Data Analyst",
            "department": "Sales",
            "manager": {"mail": "admin@test.com"},
        }
    )
    yield client, admin_token, fake
    entra.set_client_factory(None)
    group_resync._reset_for_tests()


def _read() -> str:
    from app.auth import group_resync

    return group_resync.resync_user(
        "analyst1", "analyst@test.com", min_age_seconds=0, trigger="freshness", source=CLOCK
    )


def _import(client, token, rows, source="hr"):
    return client.put(
        f"/api/admin/directory/sources/{source}",
        json={"generated_at": "2026-11-07T08:00:00Z", "rows": rows},
        headers=_auth(token),
    )


def _card(client, token) -> dict:
    r = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _entra(client, token) -> dict:
    r = client.get(SYNC, headers=_auth(token))
    assert r.status_code == 200, r.text
    providers = r.json()["providers"]
    assert [p["provider"] for p in providers] == ["entra", "okta", "google"]
    return providers[0]


HR_ROW = {"email": "analyst@test.com", "unit_path": ["Engineering", "Data"]}


def test_sync_fills_only_what_admin_and_import_leave_empty_and_keeps_a_gone_person(setup):
    from src.repositories import directory_repo

    client, admin_token, fake = setup
    assert _import(client, admin_token, [HR_ROW]).status_code == 200

    assert _read() == "applied"
    card = _card(client, admin_token)
    assert (card["title"], card["unit_path"], card["manager_email"], card["source"]) == (
        "Data Analyst",
        ["Engineering", "Data"],
        "admin@test.com",
        "hr",
    )
    entra = _entra(client, admin_token)
    assert (entra["configured"], entra["scope"], entra["missing_scope"], entra["source"]) == (
        True,
        "ok",
        None,
        "sync:entra",
    )
    assert (entra["counts"]["people"], entra["counts"]["filled"], entra["counts"]["shadowed"]) == (1, 1, 1)
    from src.repositories import directory_repo as repo

    assert repo().get("analyst@test.com")["name"] == "Ana Lytik"
    assert repo().get("analyst@test.com")["filled_from"]["name"] == "sync:entra"

    assert _import(client, admin_token, [HR_ROW]).status_code == 200
    assert _card(client, admin_token)["title"] == "Data Analyst"

    directory_repo().upsert_admin(
        "analyst@test.com",
        unit="Data",
        unit_path=["Engineering", "Data"],
        manager_email="admin@test.com",
        title="Lead",
        imported_by="admin1",
    )
    _read()
    assert _card(client, admin_token)["title"] == "Lead"

    r = _import(client, admin_token, [HR_ROW], source="sync:entra")
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "directory_source_reserved"

    del fake.users["oid-analyst"]
    assert _read() == "user_gone"
    assert _entra(client, admin_token)["counts"]["stale"] == 1
    assert _card(client, admin_token)["title"] == "Lead"


@pytest.mark.parametrize("fake_cls", [GraphWithoutUserRead])
def test_missing_user_read_permission_is_named_and_the_import_still_works(setup):
    client, admin_token, _fake = setup

    assert _read() == "unavailable:permission_missing"
    entra = _entra(client, admin_token)
    assert (entra["scope"], entra["missing_scope"], entra["last_error"]) == (
        "missing",
        "User.Read.All",
        "permission_missing",
    )
    assert "User.Read.All" in entra["hint"]
    assert _card(client, admin_token)["title"] is None
    assert _import(client, admin_token, [HR_ROW]).status_code == 200


def test_run_reads_the_due_people_and_answers_per_provider(setup):
    client, admin_token, _fake = setup

    r = client.post(f"{SYNC}/run", json={"limit": 50}, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["timed_out"] is False
    assert [p["provider"] for p in body["providers"]] == ["entra", "okta", "google"]
    assert all(set(p) == RUN_KEYS for p in body["providers"])
    entra, okta, google = body["providers"]
    assert (entra["skipped"], entra["updated"], entra["remaining"]) == (False, 1, 0)
    assert okta["skipped"] and google["skipped"]
    assert "Okta" in okta["message"] and "Admin > Settings" in okta["message"]
    assert _card(client, admin_token)["title"] == "Data Analyst"

    assert client.post(f"{SYNC}/run", json={"provider": "ldap"}, headers=_auth(admin_token)).status_code == 422
    assert client.post(f"{SYNC}/run", json={"limit": 501}, headers=_auth(admin_token)).status_code == 422


def test_run_can_reread_one_person_and_says_who_was_skipped_as_recent(setup):
    client, admin_token, fake = setup
    run = lambda body: client.post(f"{SYNC}/run", json=body, headers=_auth(admin_token))  # noqa: E731

    assert run({}).json()["providers"][0]["updated"] == 1
    fake.users["oid-analyst"]["jobTitle"] = "Lead Analyst"
    again = run({}).json()["providers"][0]
    assert (again["read"], again["recently_read"]) == (0, 1)
    assert "last 15 minutes" in again["message"]
    assert _card(client, admin_token)["title"] == "Data Analyst"

    one = run({"email": "Analyst@Test.com", "provider": "entra"}).json()["providers"][0]
    assert (one["read"], one["updated"]) == (1, 1)
    assert _card(client, admin_token)["title"] == "Lead Analyst"
    assert run({"email": "stranger@test.com"}).status_code == 404


@pytest.mark.parametrize("fake_cls", [GraphWithoutUserRead])
def test_a_person_blocked_on_a_missing_permission_is_not_remaining_work(setup):
    client, admin_token, _fake = setup

    entra = client.post(f"{SYNC}/run", json={}, headers=_auth(admin_token)).json()["providers"][0]
    assert (entra["failed"], entra["remaining"], entra["blocked"]) == (1, 0, 1)
    assert entra["missing_scope"] == "User.Read.All"
    assert "User.Read.All" in entra["message"]
    assert "granted in the provider" in entra["message"]
    assert "Run it again" not in entra["message"]


def test_switch_off_reads_nothing_answers_409_and_hides_the_tools(setup, tmp_path):
    from app.api.mcp.foundation_tools import feature_hidden_tool_names
    from app.auth import group_resync
    from src.repositories import group_sync_state_repo

    client, admin_token, _fake = setup
    analyst_token = create_access_token("analyst1", "analyst@test.com")
    tools = {"admin_directory_sync_status", "admin_directory_sync_run"}
    assert tools.isdisjoint(feature_hidden_tool_names())

    for switches, error in (({"sync": False}, "directory_sync_off"), ({"people": False}, "people_disabled")):
        _set_switches(tmp_path, **switches)
        assert client.get(SYNC, headers=_auth(analyst_token)).status_code == 403
        assert client.post(f"{SYNC}/run", json={}, headers=_auth(analyst_token)).status_code == 403
        refused = [client.get(SYNC, headers=_auth(admin_token)), client.post(f"{SYNC}/run", headers=_auth(admin_token))]
        assert [(r.status_code, r.json()["detail"]["error"]) for r in refused] == [(409, error)] * 2
        assert group_resync._sources()[CLOCK].configured() is False
        assert tools <= feature_hidden_tool_names()

    assert group_sync_state_repo().get("analyst1", CLOCK) is None
