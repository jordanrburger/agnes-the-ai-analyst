"""Inbound agent triggers on the frozen DuckDB app-state backend.

The feature is Postgres-only (A3 ratchet). On a DuckDB-backed instance every
management route must answer the typed ``501 requires_postgres_backend``,
never a raw 500, and the public fire route must stay a ``404`` while the
feature flag is off (its default). The full behaviour is pinned on Postgres
in ``tests/db_pg/test_agent_triggers_pg.py``.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.delenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", raising=False)

    from src.db import get_system_db
    from src.repositories import agents_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()
    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="owner1", name="Coder", slug="coder")

    return {
        "client": TestClient(shared_app),
        "headers": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
    }


def _assert_typed_501(resp):
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"


def test_list_is_a_typed_501(env):
    _assert_typed_501(env["client"].get("/api/v1/agents/coder/triggers", headers=env["headers"]))


def test_create_is_a_typed_501(env):
    resp = env["client"].post(
        "/api/v1/agents/coder/triggers",
        json={"name": "t", "verifier": "agnes", "prompt_template": "hi"},
        headers=env["headers"],
    )
    _assert_typed_501(resp)


def test_fire_is_a_404_while_the_flag_is_off(env):
    resp = env["client"].post("/api/v1/triggers/anything/fire", content=b"{}")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "trigger_not_found"


def test_the_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", raising=False)
    from app.instance_config import get_agent_inbound_triggers_enabled

    assert get_agent_inbound_triggers_enabled() is False
    monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "1")
    assert get_agent_inbound_triggers_enabled() is True
