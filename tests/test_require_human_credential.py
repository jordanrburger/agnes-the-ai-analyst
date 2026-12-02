from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user, require_human_credential
from app.auth.jwt import create_access_token
from app.auth.session_principal import AgentPrincipal


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import get_system_db
    from src.repositories import agents_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()
    agent = agents_repo().get_or_create_default("owner1")

    app = FastAPI()

    @app.get("/api/v1/agents/probe")
    @app.get("/probe")
    def probe(user=Depends(require_human_credential)):
        return {"ok": True}

    return {"app": app, "client": TestClient(app), "agent_id": agent["id"]}


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pat(surface: str = "all", typ: str = "pat", agent_id: str | None = None) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {"agent_id": agent_id} if agent_id else None
    token = create_access_token(
        user_id="owner1", email="owner@test.com", token_id=token_id, typ=typ, extra_claims=extra
    )
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        **({"agent_id": agent_id} if agent_id else {"surface": surface}),
    )
    return token


def test_interactive_session_allowed(env):
    token = create_access_token(user_id="owner1", email="owner@test.com")
    assert env["client"].get("/probe", headers=_headers(token)).status_code == 200


def test_full_surface_pat_allowed(env):
    assert env["client"].get("/probe", headers=_headers(_pat("all"))).status_code == 200


def test_stack_pat_forbidden(env):
    r = env["client"].get("/probe", headers=_headers(_pat("stack")))
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "stack_surface_credential"
    assert "agnes auth import-token" in detail["message"]
    assert "never put it in a sandbox" in detail["message"]


def test_agent_pat_forbidden(env):
    token = _pat("all", typ="agent_pat", agent_id=env["agent_id"])
    r = env["client"].get("/api/v1/agents/probe", headers=_headers(token))
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "agent_pat_not_allowed"
    assert "web UI" in detail["message"]
    assert "import-token" not in detail["message"]


def test_agent_principal_forbidden(env):
    principal = AgentPrincipal.__new__(AgentPrincipal)
    env["app"].dependency_overrides[get_current_user] = lambda: principal
    r = env["client"].get("/probe")
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "restricted_principal_not_allowed"


def _chat_session_id() -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.WEB).id


def test_chat_scoped_jwt_forbidden(env):
    token = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        extra_claims={"scope": "chat", "chat_session_id": _chat_session_id()},
    )
    r = env["client"].get("/probe", headers=_headers(token))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "sandbox_credential_not_allowed"
    assert "import-token" not in r.json()["detail"]["message"]


def test_no_agent_or_sandbox_refusal_tells_the_caller_to_get_a_stronger_token(env):
    principal = AgentPrincipal.__new__(AgentPrincipal)
    cases = {
        "agent_pat_not_allowed": _headers(_pat("all", typ="agent_pat", agent_id=env["agent_id"])),
        "sandbox_credential_not_allowed": _headers(
            create_access_token(
                user_id="owner1",
                email="owner@test.com",
                extra_claims={"scope": "chat", "chat_session_id": _chat_session_id()},
            )
        ),
    }
    for code, headers in cases.items():
        r = env["client"].get("/api/v1/agents/probe", headers=headers)
        assert r.status_code == 403
        detail = r.json()["detail"]
        assert detail["code"] == code
        assert "import-token" not in detail["message"]
        assert "full-surface" not in detail["message"]

    env["app"].dependency_overrides[get_current_user] = lambda: principal
    r = env["client"].get("/probe")
    detail = r.json()["detail"]
    assert detail["code"] == "restricted_principal_not_allowed"
    assert "import-token" not in detail["message"]
    assert "full-surface" not in detail["message"]


def test_mcp_connector_token_gets_the_sandbox_code(env):
    from tests.helpers.auth import mint_mcp_oauth_token

    token = mint_mcp_oauth_token("owner1", "owner@test.com")
    r = env["client"].get("/probe", headers=_headers(token))
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "sandbox_credential_not_allowed"
    assert "import-token" not in detail["message"]
    assert "full-surface" not in detail["message"]
