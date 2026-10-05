from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("ua", "ub", "uc"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="ag_x", owner_user_id="uc", name="X", slug="x", connections_mode="selected")
    resource_grants_repo().create(everyone, "agent", "ag_x", assigned_by="test")
    agents_repo().create(id="ag_y", owner_user_id="ua", name="Y", slug="y", tables_mode="selected")
    resource_grants_repo().create(everyone, "agent", "ag_y", assigned_by="test")

    from app.api.wallet_caller import resolve_wallet_caller
    from app.api.wallet_purchases import require_wallet_spender

    app = FastAPI()

    @app.get("/api/v1/wallet/status")
    def probe(caller=Depends(resolve_wallet_caller)):
        return {
            "user_id": caller.user_id,
            "agent_id": caller.agent_id,
            "funding_user_id": caller.funding_user_id,
            "human": caller.human,
            "session_id": caller.session_id,
            "turn_id": caller.turn_id,
            "credential_kind": caller.credential_kind,
            "authority_agent": caller.authority.agent_id,
            "authority_user": caller.authority.user_id,
        }

    @app.get("/api/v1/wallet/services")
    def spender_probe(resolved=Depends(require_wallet_spender)):
        spender, user_id = resolved
        return {
            "agent_id": spender.agent_id,
            "session_id": spender.session_id,
            "funding_user_id": spender.funding_user_id,
            "user_id": user_id,
        }

    return TestClient(app)


def _get(client, token):
    return client.get("/api/v1/wallet/status", headers={"Authorization": f"Bearer {token}"})


def _pat(sub, agent_id=None):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=sub,
        email=f"{sub}@test.com",
        token_id=token_id,
        typ="agent_pat" if agent_id else "pat",
        omit_exp=True,
        extra_claims={"agent_id": agent_id} if agent_id else None,
    )
    access_token_repo().create(
        id=token_id,
        user_id=sub,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None,
        **({"agent_id": agent_id} if agent_id else {}),
    )
    return token


def _session(user, agent_id="ag_x"):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=f"{user}@test.com", surface=Surface.API, agent_id=agent_id).id


def _identity_token(session_id):
    from app.api.broker import _mint_identity_jwt

    return _mint_identity_jwt(session_id)


def test_resolver_identity_per_credential_kind(env):
    r = _get(env, _pat("uc", "ag_x"))
    assert r.status_code == 200, r.text
    assert r.json() | {"turn_id": None} == {
        "user_id": "uc",
        "agent_id": "ag_x",
        "funding_user_id": "uc",
        "human": False,
        "session_id": None,
        "turn_id": None,
        "credential_kind": "agent_pat",
        "authority_agent": "ag_x",
        "authority_user": "uc",
    }

    own = _session("uc")
    bridge = create_access_token(
        user_id="uc", email="uc@test.com", extra_claims={"scope": "mcp-oauth", "chat_session_id": own}
    )
    body = _get(env, bridge).json()
    assert (body["credential_kind"], body["agent_id"], body["funding_user_id"], body["session_id"]) == (
        "mcp_bridge",
        "ag_x",
        "uc",
        own,
    )
    assert body["human"] is False

    relay = create_access_token(
        user_id="uc", email="uc@test.com", extra_claims={"scope": "chat", "chat_session_id": own}
    )
    body = _get(env, relay).json()
    assert (body["credential_kind"], body["agent_id"], body["funding_user_id"], body["session_id"]) == (
        "agent_session",
        "ag_x",
        "uc",
        own,
    )
    assert body["human"] is False

    person = _get(env, create_access_token(user_id="ua", email="ua@test.com")).json()
    assert (person["credential_kind"], person["agent_id"], person["funding_user_id"], person["human"]) == (
        "person_session",
        None,
        "ua",
        True,
    )
    assert person["authority_user"] == "ua" and person["authority_agent"] is None

    pat = _get(env, _pat("ua")).json()
    assert (pat["credential_kind"], pat["agent_id"], pat["funding_user_id"], pat["human"]) == (
        "person_pat",
        None,
        "ua",
        True,
    )


def test_unresolved_identities_are_refused(env):
    import sqlalchemy as sa

    from src.repositories import chat_session_repo

    no_agent = _session("uc", agent_id=None)
    co = _session("uc")
    with chat_session_repo()._engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET is_co_session = TRUE WHERE id = :id"), {"id": co})
    other = _session("ua")

    def token(session_id):
        return create_access_token(
            user_id="uc", email="uc@test.com", extra_claims={"scope": "chat", "chat_session_id": session_id}
        )

    for session_id in (no_agent, other):
        r = _get(env, token(session_id))
        assert r.status_code == 403, (session_id, r.text)
        assert r.json()["detail"]["code"] == "caller_unresolved"
    assert _get(env, token(co)).status_code == 401
    bridge = create_access_token(
        user_id="uc", email="uc@test.com", extra_claims={"scope": "mcp-oauth", "chat_session_id": other}
    )
    r = _get(env, bridge)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "caller_unresolved"


def test_agent_principal_user_id_is_original_caller(env):
    session_id = _session("ub")
    r = _get(env, _identity_token(session_id))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_id"] == "ub"
    assert body["funding_user_id"] == "ub"
    assert body["agent_id"] == "ag_x"
    assert body["credential_kind"] == "agent_session"
    assert body["session_id"] == session_id
    assert body["authority_agent"] == "ag_x"
    assert body["human"] is False


def test_wallet_spender_unchanged(env):
    def spender(token):
        return env.get("/api/v1/wallet/services", headers={"Authorization": f"Bearer {token}"})

    assert spender(_pat("uc", "ag_x")).json() == {
        "agent_id": "ag_x",
        "session_id": None,
        "funding_user_id": "uc",
        "user_id": "uc",
    }
    session_id = _session("ub")
    assert spender(_identity_token(session_id)).json() == {
        "agent_id": "ag_x",
        "session_id": session_id,
        "funding_user_id": "ub",
        "user_id": "ub",
    }
    for token in (create_access_token(user_id="ua", email="ua@test.com"), _pat("ua")):
        r = spender(token)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "wallet_requires_agent"


def test_delegated_child_session_resolves_to_delegate_for_original_caller(env):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    parent = chat_session_repo().create_session(user_email="ub@test.com", surface=Surface.API, agent_id="ag_x")
    child = chat_session_repo().create_session(
        user_email="ub@test.com",
        surface=Surface.API,
        agent_id="ag_y",
        delegation_depth=parent.delegation_depth + 1,
    )
    body = _get(env, _identity_token(child.id)).json()
    assert (body["user_id"], body["funding_user_id"], body["agent_id"], body["session_id"]) == (
        "ub",
        "ub",
        "ag_y",
        child.id,
    )
    assert body["credential_kind"] == "agent_session" and body["human"] is False


def test_session_funding_user_must_be_the_caller(env, monkeypatch):
    own = _session("uc")
    relay = create_access_token(
        user_id="uc", email="uc@test.com", extra_claims={"scope": "chat", "chat_session_id": own}
    )
    assert _get(env, relay).status_code == 200
    monkeypatch.setattr("app.api.wallet_caller.funding_user_id_for_session", lambda session_id: "ua")
    r = _get(env, relay)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "caller_unresolved"


def test_data_app_credentials_are_not_wallet_callers(env):
    from starlette.requests import Request

    from app.api.wallet_caller import CallerNotResolved, resolve
    from app.auth.session_principal import DataAppViewerPrincipal

    owner = {"id": "ua", "email": "ua@test.com"}
    for scope in ("data-app:report", "data-app-viewer:report"):
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
        request.state.token_payload = {"typ": "pat", "scope": scope}
        with pytest.raises(CallerNotResolved):
            resolve(request, owner)
    viewer = DataAppViewerPrincipal(
        slug="report",
        app_id="app1",
        owner_user_id="ua",
        owner_email="ua@test.com",
        viewer_user_id="ub",
        viewer_email="ub@test.com",
        intersection={},
    )
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})
    with pytest.raises(CallerNotResolved):
        resolve(request, viewer)
