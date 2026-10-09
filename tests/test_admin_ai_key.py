from __future__ import annotations

import os

import pytest
from cryptography.fernet import Fernet

URL = "/api/admin/ai/key"


@pytest.fixture
def vault(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    yield
    os.environ.pop("LLM_API_KEY", None)


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def test_only_admins_can_set_the_ai_key(seeded_app, vault):
    client = seeded_app["client"]
    assert client.put(URL, json={"value": "sk-ant-x"}).status_code == 401
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.put(URL, json={"value": "sk-ant-x"}, headers=analyst).status_code == 403


def test_the_key_goes_to_the_vault_and_never_to_the_config_file(seeded_app, vault):
    from app.secrets import _state_dir
    from src.repositories import system_secrets_repo

    r = seeded_app["client"].put(URL, json={"value": "sk-ant-secret-value"}, headers=_auth(seeded_app))
    assert r.status_code == 200
    assert r.json() == {"env_var": "LLM_API_KEY", "reference": "${LLM_API_KEY}"}
    assert system_secrets_repo().get("env_overlay/LLM_API_KEY") == "sk-ant-secret-value"
    assert os.environ["LLM_API_KEY"] == "sk-ant-secret-value"
    for path in _state_dir().rglob("*"):
        if path.is_file():
            assert "sk-ant-secret-value" not in path.read_text(errors="ignore"), path


def test_removing_the_key_clears_it_and_is_audited(seeded_app, vault):
    from src.repositories import audit_repo, system_secrets_repo

    seeded_app["client"].put(URL, json={"value": "sk-ant-secret-value"}, headers=_auth(seeded_app))
    assert seeded_app["client"].delete(URL, headers=_auth(seeded_app)).status_code == 204
    assert not system_secrets_repo().has("env_overlay/LLM_API_KEY")
    assert "LLM_API_KEY" not in os.environ
    rows, _ = audit_repo().query(action="ai.key.update", limit=5)
    assert len(rows) == 2
    assert all("sk-ant" not in str(row) for row in rows)


def test_an_empty_key_is_refused(seeded_app, vault):
    assert seeded_app["client"].put(URL, json={"value": "  "}, headers=_auth(seeded_app)).status_code == 422
