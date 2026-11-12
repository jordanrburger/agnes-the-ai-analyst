from __future__ import annotations

import os

import pytest
from cryptography.fernet import Fernet

URL = "/api/admin/ai/key"


@pytest.fixture
def vault(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def test_only_admins_can_set_the_ai_key(seeded_app, vault):
    client = seeded_app["client"]
    assert client.put(URL, json={"value": "sk-ant-x"}).status_code == 401
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.put(URL, json={"value": "sk-ant-x"}, headers=analyst).status_code == 403


def test_the_key_goes_to_the_vault_and_the_ai_features_use_it(seeded_app, vault):
    from app.secrets import _state_dir
    from connectors.llm.factory import create_extractor, page_ai_key
    from src.repositories import system_secrets_repo

    client = seeded_app["client"]
    assert client.get(URL, headers=_auth(seeded_app)).json() == {"set": False}
    assert client.put(URL, json={"value": "sk-ant-secret-value"}, headers=_auth(seeded_app)).status_code == 204
    assert client.get(URL, headers=_auth(seeded_app)).json() == {"set": True}
    assert system_secrets_repo().get("ai/api_key") == "sk-ant-secret-value"
    assert page_ai_key() == "sk-ant-secret-value"
    assert create_extractor({"model": "claude-haiku-4-5-20251001"})._client.api_key == "sk-ant-secret-value"
    assert "LLM_API_KEY" not in os.environ
    for path in _state_dir().rglob("*"):
        if path.is_file():
            assert "sk-ant-secret-value" not in path.read_text(errors="ignore"), path


def test_removing_the_key_clears_it_and_is_audited(seeded_app, vault):
    from connectors.llm.factory import page_ai_key
    from src.repositories import audit_repo

    seeded_app["client"].put(URL, json={"value": "sk-ant-secret-value"}, headers=_auth(seeded_app))
    assert seeded_app["client"].delete(URL, headers=_auth(seeded_app)).status_code == 204
    assert page_ai_key() == ""
    rows, _ = audit_repo().query(action="ai.key.update", limit=5)
    assert len(rows) == 2
    assert all("sk-ant" not in str(row) for row in rows)


def test_an_empty_key_is_refused(seeded_app, vault):
    assert seeded_app["client"].put(URL, json={"value": "  "}, headers=_auth(seeded_app)).status_code == 422


def test_a_provider_key_is_its_own_vault_row(seeded_app, vault):
    from connectors.llm.factory import page_ai_key, provider_key
    from src.repositories import system_secrets_repo

    client = seeded_app["client"]
    url = "/api/admin/ai/providers/gw/key"
    assert client.put(url, json={"value": "sk-gw"}, headers=_auth(seeded_app)).status_code == 404
    routing_on = {"sections": {"features": {"llm_model_routing_enabled": True}}}
    assert client.post("/api/admin/server-config", json=routing_on, headers=_auth(seeded_app)).status_code == 200
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.put(url, json={"value": "sk-gw"}, headers=analyst).status_code == 403
    assert client.put(url, json={"value": "sk-gw"}, headers=_auth(seeded_app)).status_code == 204
    assert system_secrets_repo().get("ai/providers/gw/api_key") == "sk-gw"
    assert (provider_key("gw"), page_ai_key()) == ("sk-gw", "")
    bad_name = client.put("/api/admin/ai/providers/GW!/key", json={"value": "x"}, headers=_auth(seeded_app))
    assert bad_name.status_code == 422
