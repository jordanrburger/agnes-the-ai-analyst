"""/api/admin/support-secrets: admin-gated, write-only, vault-backed.

Same contract as /api/admin/slack-secrets (tests/test_admin_slack_secrets.py),
plus the one rule the support secrets add: a value under
``support_config.MIN_SECRET_LENGTH`` is refused with a 400 rather than stored,
because stored it would read as unset and switch the feature off silently.

The end-to-end tests drive the real inbound receiver, which checks the push
secret before anything else: 503 while it is unset, 401 for a wrong bearer
once it is set. That is what proves a vault write is picked up by the next
request, with no restart.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests

_API = "/api/admin/support-secrets"
_PUSH = "AGNES_SUPPORT_PUSH_SECRET"
_INTAKE = "AGNES_SUPPORT_INTAKE_SECRET"
LONG_SECRET = "v" * 40


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv(_PUSH, raising=False)
    monkeypatch.delenv(_INTAKE, raising=False)
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _admin(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _status(client, headers) -> dict:
    r = client.get(_API, headers=headers)
    assert r.status_code == 200, r.text
    return {s["name"]: s for s in r.json()["secrets"]}


def _push_changes(client, token: str):
    return client.post(
        "/api/support/changes",
        json={"contract_version": 1, "changes": []},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_every_route_requires_admin(seeded_app):
    client = seeded_app["client"]
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(_API, headers=analyst).status_code == 403
    assert client.put(f"{_API}/{_PUSH}", headers=analyst, json={"value": LONG_SECRET}).status_code == 403
    assert client.delete(f"{_API}/{_PUSH}", headers=analyst).status_code == 403


@pytest.mark.parametrize("method", ["put", "delete"])
def test_an_unknown_name_is_refused(seeded_app, method):
    client = seeded_app["client"]
    kwargs = {"json": {"value": LONG_SECRET}} if method == "put" else {}
    r = getattr(client, method)(f"{_API}/DATABASE_URL", headers=_admin(seeded_app), **kwargs)
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown_support_secret"


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_value_is_refused(seeded_app, value):
    r = seeded_app["client"].put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": value})
    assert r.status_code == 400


@pytest.mark.parametrize("value", ["hunter2", "a" * 31, "  " + "a" * 31 + "  "])
def test_a_value_under_the_floor_is_refused_and_says_so(seeded_app, value):
    """Stored, it would read as unset and the feature would go off without a
    word. Surrounding whitespace does not count toward the floor, because the
    resolver strips it."""
    client = seeded_app["client"]
    r = client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": value})
    assert r.status_code == 400
    assert "32" in r.json()["detail"]
    assert _status(client, _admin(seeded_app))[_PUSH]["source"] == "unset"


def test_set_then_status_reports_vault_and_never_the_value(seeded_app):
    client = seeded_app["client"]
    r = client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert r.status_code == 200

    r = client.get(_API, headers=_admin(seeded_app))
    assert LONG_SECRET not in r.text
    row = {s["name"]: s for s in r.json()["secrets"]}[_PUSH]
    assert row == {"name": _PUSH, "source": "vault", "has_value": True, "usable": True}
    assert r.json()["min_length"] == 32


def test_the_vault_row_is_named_by_feature_not_by_variable(seeded_app):
    """The path names the secret by its variable; the row follows the
    ``<feature>/<name>`` vault convention, and DELETE clears that same row."""
    from src.repositories import system_secrets_repo

    client = seeded_app["client"]
    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert system_secrets_repo().get("support/push_secret") == LONG_SECRET
    assert system_secrets_repo().get(_PUSH) is None

    assert client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app)).status_code == 204
    assert system_secrets_repo().get("support/push_secret") is None


def test_the_value_is_stored_stripped(seeded_app):
    from app import support_config

    client = seeded_app["client"]
    client.put(f"{_API}/{_INTAKE}", headers=_admin(seeded_app), json={"value": f"  {LONG_SECRET}\n"})
    assert support_config.intake_secret() == LONG_SECRET


def test_env_shadows_the_vault_in_status(seeded_app, monkeypatch):
    client = seeded_app["client"]
    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    monkeypatch.setenv(_PUSH, "e" * 40)
    assert _status(client, _admin(seeded_app))[_PUSH]["source"] == "env"


@pytest.mark.parametrize("env_value", ["e" * 40, "too-short"])
def test_a_write_under_an_env_override_is_staged_and_says_it_is_not_active(seeded_app, monkeypatch, env_value):
    """The environment wins, so the write is not a rotation, and the answer
    must not read as one. It is still stored, so a move from the environment
    to the vault never leaves the mirror without a credential in between."""
    from app import support_config

    client = seeded_app["client"]
    monkeypatch.setenv(_PUSH, env_value)
    r = client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert r.status_code == 200
    body = r.json()
    assert (body["active"], body["source"]) == (False, "env")
    assert body["detail"].startswith("env_override")
    assert LONG_SECRET not in r.text
    assert support_config.push_secret() != LONG_SECRET

    monkeypatch.delenv(_PUSH)
    assert support_config.push_secret() == LONG_SECRET
    assert client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app)).status_code == 204


def test_a_write_with_no_override_is_active(seeded_app, monkeypatch):
    client = seeded_app["client"]
    monkeypatch.setenv(_PUSH, "   ")  # blank is no override
    r = client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert r.status_code == 200
    assert (r.json()["active"], r.json()["source"]) == (True, "vault")
    assert client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app)).status_code == 204


def test_a_short_env_value_reads_as_env_but_unusable(seeded_app, monkeypatch):
    """The one state an operator could not otherwise see: the variable is
    set, it wins, and it is refused."""
    monkeypatch.setenv(_PUSH, "too-short")
    row = _status(seeded_app["client"], _admin(seeded_app))[_PUSH]
    assert row["source"] == "env"
    assert row["has_value"] is True
    assert row["usable"] is False


def test_an_undecryptable_row_reads_as_an_unusable_vault_row_not_unset(seeded_app, monkeypatch):
    """After a vault-key change the row still exists but will not decrypt.
    Reported as unset, the card would hide the Clear button for it."""
    client = seeded_app["client"]
    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    row = _status(client, _admin(seeded_app))[_PUSH]
    assert row == {"name": _PUSH, "source": "vault", "has_value": True, "usable": False}
    assert client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app)).status_code == 204
    assert _status(client, _admin(seeded_app))[_PUSH]["source"] == "unset"


def test_delete_clears(seeded_app):
    client = seeded_app["client"]
    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app)).status_code == 204
    row = _status(client, _admin(seeded_app))[_PUSH]
    assert row["source"] == "unset"
    assert row["has_value"] is False


def test_without_a_vault_key_the_write_is_409(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    _reset_ephemeral_key_for_tests()
    r = seeded_app["client"].put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert r.status_code == 409
    assert "vault_key_not_configured" in r.json()["detail"]


def test_writes_audit_with_empty_params(seeded_app):
    from src.repositories import audit_repo

    client = seeded_app["client"]
    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app))
    client.get(_API, headers=_admin(seeded_app))
    for action in ("support.secret.set", "support.secret.clear", "support.secret.read"):
        rows, _ = audit_repo().query(action=action, limit=5)
        assert rows, action
        for row in rows:
            assert LONG_SECRET not in str(row)
    set_rows, _ = audit_repo().query(action="support.secret.set", limit=5)
    assert set_rows[0]["resource"] == f"support_secret:{_PUSH}"
    assert set_rows[0]["params"] in (None, {}, "{}")


def test_a_vault_write_reaches_the_receiver_without_a_restart(seeded_app):
    """The whole point: unset -> 503; set in the vault -> the very next
    request is authenticated against it (401 for a wrong bearer); cleared ->
    503 again."""
    client = seeded_app["client"]
    assert _push_changes(client, "x" * 40).status_code == 503

    client.put(f"{_API}/{_PUSH}", headers=_admin(seeded_app), json={"value": LONG_SECRET})
    assert _push_changes(client, "x" * 40).status_code == 401

    client.delete(f"{_API}/{_PUSH}", headers=_admin(seeded_app))
    assert _push_changes(client, "x" * 40).status_code == 503
