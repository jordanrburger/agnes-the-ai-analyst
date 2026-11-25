from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth.exceptions import TransportError
from googleapiclient.errors import HttpError

from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/admin/group-sources/google"
SA_EMAIL = "agnes@project.iam.gserviceaccount.com"


def _key_json() -> str:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return json.dumps(
        {
            "type": "service_account",
            "client_email": SA_EMAIL,
            "client_id": "123456789",
            "private_key": pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


class _Resp(dict):
    def __init__(self, status):
        super().__init__()
        self.status = status
        self.reason = "x"


class _Service:
    def __init__(self, groups=None, status=None):
        self.groups_list = groups or []
        self.status = status
        self.users = []
        self.refusal = None

    def groups(self):
        return self

    def list(self, **kwargs):
        self.users.append(kwargs["userKey"])
        return self

    def execute(self):
        if self.refusal:
            raise self.refusal
        if self.status:
            raise HttpError(_Resp(self.status), b"{}")
        return {"groups": [{"email": e} for e in self.groups_list]}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    for name in (
        "GOOGLE_ADMIN_SDK_SUBJECT",
        "GOOGLE_ADMIN_SDK_SA_EMAIL",
        "GOOGLE_ADMIN_SDK_MOCK_GROUPS",
        "AGNES_GOOGLE_GROUP_PREFIX",
        "AGNES_GROUP_ADMIN_EMAIL",
    ):
        monkeypatch.delenv(name, raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app import switches

    original = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["on"] if name == "google_group_source" else original(name),
    )
    service = _Service(["acme_analysts@example.com", "other@example.com"])
    import app.auth.group_sync as gs

    monkeypatch.setattr(gs, "build_directory_service", lambda subject, sa, key: service)
    from app.auth.jwt import create_access_token

    return client, admin_token, create_access_token("analyst1", "analyst@test.com"), service, state


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _configure(client, token, **overrides):
    body = {"subject": "boss@example.com", "sa_email": SA_EMAIL, "group_prefix": "ACME_"}
    body.update(overrides)
    resp = client.put(f"{BASE}/config", json=body, headers=_h(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_gate_status_and_config_validation(env):
    client, admin_token, analyst_token, _, _ = env
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=_h(analyst_token)).status_code == 403
    body = client.get(BASE, headers=_h(admin_token)).json()
    assert (body["managed"], body["enabled"], body["key_present"], body["subject"]) == (False, False, False, "")
    assert "admin.directory.group.readonly" in body["it_request"]
    bad = client.put(f"{BASE}/config", json={"subject": "not-an-email"}, headers=_h(admin_token))
    assert bad.status_code == 422 and "subject" in bad.text
    saved = _configure(client, admin_token, admin_group=" Admins@Example.com ")
    assert (saved["group_prefix"], saved["admin_group"], saved["enabled"], saved["managed"]) == (
        "acme_",
        "admins@example.com",
        False,
        False,
    )
    assert _configure(client, admin_token)["admin_group"] == "admins@example.com"
    assert _configure(client, admin_token, admin_group="")["admin_group"] == ""


def test_service_account_key_is_validated_and_never_echoed(env):
    client, admin_token, analyst_token, _, _ = env
    assert client.put(f"{BASE}/service-account-key", json={"value": "x"}, headers=_h(admin_token)).status_code == 422
    forbidden = client.put(f"{BASE}/service-account-key", json={"value": _key_json()}, headers=_h(analyst_token))
    assert forbidden.status_code == 403
    value = _key_json()
    assert client.put(f"{BASE}/service-account-key", json={"value": value}, headers=_h(admin_token)).status_code == 204
    status = client.get(BASE, headers=_h(admin_token))
    assert status.json()["key_present"] is True and status.json()["key_client_email"] == SA_EMAIL
    assert "PRIVATE KEY" not in status.text
    assert client.delete(f"{BASE}/service-account-key", headers=_h(admin_token)).status_code == 204
    assert client.get(BASE, headers=_h(admin_token)).json()["key_present"] is False


def test_probe_reports_prefix_match_and_error_codes(env):
    client, admin_token, _, service, _ = env
    _configure(client, admin_token, admin_group="acme_analysts@example.com")
    test = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert test["ok"] and service.users[-1] == "admin@test.com"
    assert [(g["email"], g["matches_prefix"]) for g in test["groups"]] == [
        ("acme_analysts@example.com", True),
        ("other@example.com", False),
    ]
    assert test["admin_group"]["in_groups"] is True and test["admin_group"]["matches_prefix"] is True
    for status, code in ((404, "user_not_found"), (403, "permission_missing"), (429, "rate_limited")):
        service.status = status
        assert client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()["error_code"] == code
    service.status = None
    service.refusal = TransportError(
        "Error calling the IAM signBlob API: {}".format(json.dumps({"error": {"status": "PERMISSION_DENIED"}}).encode())
    )
    refused = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert refused["error_code"] == "signing_not_granted"
    assert SA_EMAIL in refused["hint"] and "Service Account Token Creator" in refused["hint"]
    service.refusal = None


def test_turn_on_needs_a_passing_probe_and_turn_off_purges_memberships(env):
    client, admin_token, _, service, _ = env
    failed = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert failed["enabled"] is False and failed["test"]["error_code"] == "not_configured"
    _configure(client, admin_token)
    service.status = 403
    refused = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert refused["enabled"] is False and refused["test"]["error_code"] == "permission_missing"
    assert client.get(BASE, headers=_h(admin_token)).json()["managed"] is False
    service.status = None
    on = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert on["enabled"] is True
    status = client.get(BASE, headers=_h(admin_token)).json()
    assert status["managed"] is True and status["enabled"] is True

    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().ensure("acme_analysts@example.com")
    user_group_members_repo().replace_google_sync_groups("analyst1", [group["id"]], added_by="system:google-sync")
    assert client.get(BASE, headers=_h(admin_token)).json()["google_memberships"] == 1
    from src.repositories import google_group_sync_state_repo

    fetch_started = google_group_sync_state_repo().db_now()
    off = client.put(f"{BASE}/state", json={"enabled": False}, headers=_h(admin_token)).json()
    assert (off["enabled"], off["removed_memberships"]) == (False, 1)
    assert client.get(BASE, headers=_h(admin_token)).json()["google_memberships"] == 0
    assert user_groups_repo().get_by_name("acme_analysts@example.com") is not None
    assert not google_group_sync_state_repo().apply_snapshot(
        "analyst1", [group["id"]], fetch_started, "system:google-sync"
    )


def test_taking_over_copies_blank_fields_from_the_environment(env, monkeypatch):
    client, admin_token, _, _, _ = env
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SUBJECT", "boss@example.com")
    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "Env_")
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SA_EMAIL", SA_EMAIL)
    status = client.get(BASE, headers=_h(admin_token)).json()
    assert status["environment"]["active"] is True and status["environment"]["group_prefix"] == "env_"
    assert client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["enabled"] is True
    taken = client.get(BASE, headers=_h(admin_token)).json()
    assert (taken["managed"], taken["subject"], taken["group_prefix"]) == (True, "boss@example.com", "env_")


def test_a_cleared_admin_group_is_not_copied_from_the_environment(env, monkeypatch):
    client, admin_token, _, _, _ = env
    monkeypatch.setenv("AGNES_GROUP_ADMIN_EMAIL", "acme_analysts@example.com")
    _configure(client, admin_token, admin_group="")
    assert client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["enabled"] is True
    assert client.get(BASE, headers=_h(admin_token)).json()["admin_group"] == ""


def test_a_stored_key_is_not_used_by_the_sync_before_takeover(env, monkeypatch):
    client, admin_token, _, service, _ = env
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SUBJECT", "boss@example.com")
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_SA_EMAIL", SA_EMAIL)
    resp = client.put(f"{BASE}/service-account-key", json={"value": _key_json()}, headers=_h(admin_token))
    assert resp.status_code == 204, resp.text
    import app.auth.group_sync as gs

    keys: list = []
    monkeypatch.setattr(gs, "build_directory_service", lambda subject, sa, key: keys.append(key) or service)
    gs.fetch_user_groups_outcome("analyst@test.com")
    assert keys == [None]


def test_changing_the_admin_address_turns_the_source_off_without_purging(env):
    client, admin_token, _, _, _ = env
    _configure(client, admin_token)
    assert client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()["enabled"] is True
    assert _configure(client, admin_token, subject="other-boss@example.com")["enabled"] is False


def test_switch_off_closes_every_route(env):
    client, admin_token, _, _, state = env
    state["on"] = False
    for method, path, body in (
        ("GET", BASE, None),
        ("PUT", f"{BASE}/config", {"subject": "boss@example.com"}),
        ("PUT", f"{BASE}/service-account-key", {"value": "x"}),
        ("DELETE", f"{BASE}/service-account-key", None),
        ("POST", f"{BASE}/test", {}),
        ("PUT", f"{BASE}/state", {"enabled": True}),
    ):
        assert client.request(method, path, json=body, headers=_h(admin_token)).status_code == 404, (method, path)
