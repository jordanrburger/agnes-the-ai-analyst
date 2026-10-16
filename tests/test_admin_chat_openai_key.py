import pytest

from cryptography.fernet import Fernet


@pytest.fixture(autouse=True)
def native_runtime_enabled(monkeypatch):
    from app import instance_config

    original = instance_config.feature_enabled
    monkeypatch.setattr(
        instance_config,
        "feature_enabled",
        lambda *keys, **kwargs: True if keys == ("features", "native_agent_runtime") else original(*keys, **kwargs),
    )


def test_openai_key_is_admin_only_write_only_rotatable_and_audited(seeded_app, monkeypatch):
    from src.repositories import audit_repo, system_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    client = seeded_app["client"]
    url = "/api/admin/chat/openai-key"
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.put(url, json={"value": "sample"}).status_code == 401
    assert client.put(url, json={"value": "sample"}, headers=analyst).status_code == 403
    assert client.put(url, json={"value": " "}, headers=admin).status_code == 422
    assert client.get(url, headers=admin).json() == {"has_value": False}
    for value in ("test-key-one", "test-key-two"):
        assert client.put(url, json={"value": value}, headers=admin).status_code == 204
        assert client.get(url, headers=admin).json() == {"has_value": True}
        assert system_secrets_repo().get("chat/openai_api_key") == value
    assert client.delete(url, headers=admin).status_code == 204
    assert client.get(url, headers=admin).json() == {"has_value": False}
    events, _ = audit_repo().query(action="chat.openai_key.update", limit=10)
    assert events
    assert all("test-key-" not in str(event) for event in events)


def test_openai_key_requires_instance_opt_in(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import instance_config
    from app.api import admin_chat_openai_key

    monkeypatch.setattr(instance_config, "feature_enabled", lambda *keys, **kwargs: False)
    monkeypatch.setattr(admin_chat_openai_key, "system_secrets_repo", lambda: SimpleNamespace(has=lambda key: False))
    monkeypatch.setattr(admin_chat_openai_key, "log_safe", lambda **kwargs: None)
    app = FastAPI()
    app.include_router(admin_chat_openai_key.router)
    app.dependency_overrides[admin_chat_openai_key.require_admin] = lambda: {"id": "admin"}
    response = TestClient(app).get("/api/admin/chat/openai-key")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "native_agent_runtime_disabled"
