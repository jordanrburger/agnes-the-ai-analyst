"""``/api/admin/observability/otlp-headers`` — the OTLP trace collector's
auth headers, a write-only vault secret (``otlp/headers``) the exporter and
the broker relay read per batch."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from src.observability import otel

PATH = "/api/admin/observability/otlp-headers"


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_every_verb_requires_admin(seeded_app, method):
    kwargs = {"json": {"value": "k=v"}} if method == "put" else {}
    r = getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["analyst_token"]), **kwargs)
    assert r.status_code == 403


def test_absent_by_default(seeded_app):
    r = seeded_app["client"].get(PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert r.json() == {"has_value": False}


def test_set_reaches_the_collector_resolution_and_is_never_returned(seeded_app, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]

    r = client.put(PATH, headers=admin, json={"value": "Authorization=Bearer%20tok"})
    assert r.status_code == 204, r.text
    target = otel.collector()
    assert (target.endpoint, dict(target.headers)) == ("https://collector.example", {"Authorization": "Bearer tok"})

    r = client.get(PATH, headers=admin)
    assert r.json() == {"has_value": True}
    assert "tok" not in r.text


def test_delete_clears(seeded_app, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put(PATH, headers=admin, json={"value": "k=v"})
    assert client.delete(PATH, headers=admin).status_code == 204
    assert client.get(PATH, headers=admin).json() == {"has_value": False}
    assert otel.collector() == otel.ExportTarget("instance", "https://collector.example")


def test_a_row_that_no_longer_decrypts_pauses_export(seeded_app, monkeypatch):
    """A rotated or wrong ``AGNES_VAULT_KEY`` makes the repository answer
    ``None`` for a row that exists; that must not read as "no credential"."""
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    admin = _auth(seeded_app["admin_token"])
    assert seeded_app["client"].put(PATH, headers=admin, json={"value": "Authorization=tok"}).status_code == 204
    assert otel.collector() is not None

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    assert seeded_app["client"].get(PATH, headers=admin).json() == {"has_value": True}
    assert otel.collector() is None


def test_an_empty_value_is_refused(seeded_app):
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": "  "})
    assert r.status_code == 400


def test_a_crlf_value_is_refused_without_echo_and_stores_nothing(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": "Authorization=super-secret%0D%0AX-Evil:%201"})
    assert r.status_code == 422, r.text
    assert "super-secret" not in r.text
    assert "X-Evil" not in r.text
    assert client.get(PATH, headers=admin).json() == {"has_value": False}


@pytest.mark.parametrize("value", ["Authorization=%20Bearer%20tok", "Authorization=Bearer%C2%A0tok", "Bearer tok"])
def test_a_value_an_http_client_would_refuse_is_refused(seeded_app, value):
    admin = _auth(seeded_app["admin_token"])
    r = seeded_app["client"].put(PATH, headers=admin, json={"value": value})
    assert r.status_code == 422, r.text
    assert "tok" not in r.text
    assert seeded_app["client"].get(PATH, headers=admin).json() == {"has_value": False}


def test_a_non_token_key_is_refused(seeded_app):
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": "bad key=v"})
    assert r.status_code == 422


def test_without_a_vault_key_the_write_is_refused(seeded_app, monkeypatch):
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()

    def _refuse(*a, **k):
        raise VaultKeyNotConfiguredError("no key")

    monkeypatch.setattr(type(repo), "upsert", _refuse)
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": "k=v"})
    assert r.status_code == 409
    assert "vault_key_not_configured" in r.text


@pytest.mark.parametrize(
    ("method", "action"),
    [
        ("put", "observability.otlp_headers.set"),
        ("delete", "observability.otlp_headers.clear"),
        ("get", "observability.otlp_headers.read"),
    ],
)
def test_every_verb_is_audited_without_the_value(seeded_app, method, action):
    from src.repositories import audit_repo

    kwargs = {"json": {"value": "k=super-secret-value"}} if method == "put" else {}
    getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["admin_token"]), **kwargs)
    rows, _ = audit_repo().query(action=action, limit=20)
    assert rows
    assert "super-secret-value" not in str(rows[0])


@pytest.mark.parametrize(
    ("path", "action"),
    [
        (PATH, "observability.otlp_headers.read"),
        ("/api/admin/artifacts/usage-telemetry/headers", "artifact.usage_telemetry.headers.read"),
    ],
)
def test_one_presence_read_writes_one_audit_row(seeded_app, path, action):
    """The handler audits itself from a worker thread; the fallback
    middleware must see that write (the per-request counter is a shared box)
    and not record the read a second time."""
    from src.repositories import audit_repo

    before = len(audit_repo().query(action=action, limit=100)[0])
    assert seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"])).status_code == 200
    assert len(audit_repo().query(action=action, limit=100)[0]) == before + 1
