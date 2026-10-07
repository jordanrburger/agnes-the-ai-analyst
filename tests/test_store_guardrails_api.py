from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import instance_config


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    for name in ("state", "analytics", "extracts"):
        (tmp_path / name).mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def _token(client: TestClient) -> dict[str, str]:
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(
        id="ada",
        email="ada@example.com",
        name="ada",
        password_hash=PasswordHasher().hash("UserPass1!"),
    )
    conn.close()
    r = client.post("/auth/token", json={"email": "ada@example.com", "password": "UserPass1!"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_guardrails_requires_a_signed_in_caller(client):
    assert client.get("/api/store/guardrails").status_code == 401


def test_guardrails_reports_the_defaults(client):
    r = client.get("/api/store/guardrails", headers=_token(client))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "min_description_chars": 60,
        "min_command_description_chars": 25,
        "min_distinct_words": 5,
        "min_body_chars": 200,
    }


def test_guardrails_follows_the_instance_config_on_every_call(client, monkeypatch):
    headers = _token(client)
    overrides = {"min_description_chars": 90, "min_body_chars": 400}

    real_get_value = instance_config.get_value

    def fake_get_value(*keys, default=None):
        if len(keys) == 2 and keys[0] == "guardrails" and keys[1] in overrides:
            return overrides[keys[1]]
        return real_get_value(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake_get_value)
    body = client.get("/api/store/guardrails", headers=headers).json()
    assert body["min_description_chars"] == 90
    assert body["min_body_chars"] == 400
    assert body["min_command_description_chars"] == 25
