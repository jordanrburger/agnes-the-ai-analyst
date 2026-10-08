from __future__ import annotations

import io

import pytest
from cryptography.fernet import Fernet

from app import kai_e2b_key
from app.secrets_vault import _reset_ephemeral_key_for_tests
from scripts import kai_e2b_key as cli

PATH = "/api/admin/kai/e2b-key"
VALUE = "e2b_abc123"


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
    kwargs = {"json": {"value": VALUE}} if method == "put" else {}
    r = getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["analyst_token"]), **kwargs)
    assert r.status_code == 403


def test_absent_by_default(seeded_app):
    r = seeded_app["client"].get(PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert r.json() == {"has_value": False}


def test_set_is_never_returned(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": VALUE})
    assert r.status_code == 204
    assert VALUE not in r.text
    r = client.get(PATH, headers=admin)
    assert r.json() == {"has_value": True}
    assert "abc123" not in r.text
    assert kai_e2b_key.read() == VALUE


def test_an_empty_value_is_refused(seeded_app):
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": "  "})
    assert r.status_code == 400


@pytest.mark.parametrize("value", ["e2b_abc\nFOO=1", "e2b_a=b", "sk-123", "e2b_ "])
def test_a_malformed_value_is_refused_and_stores_nothing(seeded_app, value):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": value})
    assert r.status_code == 422, r.text
    assert "FOO" not in r.text
    assert client.get(PATH, headers=admin).json() == {"has_value": False}


def test_without_a_vault_key_the_write_is_refused(seeded_app, monkeypatch):
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()

    def _refuse(*a, **k):
        raise VaultKeyNotConfiguredError("no key")

    monkeypatch.setattr(type(repo), "upsert", _refuse)
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": VALUE})
    assert r.status_code == 409
    assert "vault_key_not_configured" in r.text


def test_delete_clears(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put(PATH, headers=admin, json={"value": VALUE})
    assert client.delete(PATH, headers=admin).status_code == 204
    assert client.get(PATH, headers=admin).json() == {"has_value": False}


@pytest.mark.parametrize(
    ("method", "action"),
    [("put", "kai.e2b_key.set"), ("delete", "kai.e2b_key.clear"), ("get", "kai.e2b_key.read")],
)
def test_every_verb_is_audited_without_the_value(seeded_app, method, action):
    from src.repositories import audit_repo

    kwargs = {"json": {"value": "e2b_supersecretvalue"}} if method == "put" else {}
    getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["admin_token"]), **kwargs)
    rows, _ = audit_repo().query(action=action, limit=20)
    assert rows
    assert "supersecretvalue" not in str(rows[0])


def test_cli_round_trip(seeded_app, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(VALUE + "\n"))
    assert cli.main(["set"]) == 0
    capsys.readouterr()

    assert cli.main(["get"]) == 0
    captured = capsys.readouterr()
    assert captured.out == VALUE

    kai_e2b_key.clear()
    assert cli.main(["get"]) == 3
    assert capsys.readouterr().out == ""

    monkeypatch.setattr("sys.stdin", io.StringIO("bad"))
    assert cli.main(["set"]) == 2


def test_cli_get_fails_on_a_row_that_no_longer_decrypts(seeded_app, monkeypatch, capsys):
    kai_e2b_key.store(VALUE)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    capsys.readouterr()
    assert cli.main(["get"]) == 1
    assert capsys.readouterr().out == ""
