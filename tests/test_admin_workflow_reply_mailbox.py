from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from src.workflows import reply_mailbox as rm

URL = "/api/admin/workflows/reply-mailbox"
BODY = {"host": "imap.agnes.invalid", "port": 993, "username": "bot", "password": "s3cret-pw", "folder": "INBOX"}


@pytest.fixture(autouse=True)
def _vault_and_switches(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    monkeypatch.setattr("app.switches.switch_value", lambda name: name in {"agent_workflows", "workflow_email_send"})
    yield
    _reset_ephemeral_key_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_reply_mailbox_is_admin_only(seeded_app):
    r = seeded_app["client"].get(URL, headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 403


def test_set_then_read_reports_presence_and_never_the_password(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    assert client.get(URL, headers=admin).json() == {"has_value": False}
    put = client.put(URL, headers=admin, json=BODY)
    assert put.status_code == 204, put.text
    read = client.get(URL, headers=admin)
    assert read.json() == {"has_value": True}
    assert "s3cret-pw" not in read.text
    secret = rm.load_secret()
    assert secret is not None and secret.identity == "bot@imap.agnes.invalid"
    assert client.delete(URL, headers=admin).status_code == 204
    assert client.get(URL, headers=admin).json() == {"has_value": False}


@pytest.mark.parametrize(
    "bad",
    [
        {**BODY, "host": ""},
        {**BODY, "port": 0},
        {**BODY, "username": ""},
        {**BODY, "password": ""},
        {**BODY, "folder": "A\r\nB"},
    ],
)
def test_an_incomplete_mailbox_is_refused_without_echoing_the_password(seeded_app, bad):
    r = seeded_app["client"].put(URL, headers=_auth(seeded_app["admin_token"]), json=bad)
    assert r.status_code in (400, 422)
    assert "s3cret-pw" not in r.text


def test_the_reply_mailbox_routes_answer_404_while_the_switch_is_off(seeded_app, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_workflows")
    r = seeded_app["client"].get(URL, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 404
