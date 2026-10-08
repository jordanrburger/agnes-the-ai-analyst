"""`agent_builder_propose` — the builder conversation's one output channel.

The live run that motivated it: under the engine's own system prompt the
model would not end its reply with the `builder_patch` trailer the profile
asked for — it reached for tools instead (listed agents, tried to publish a
store entity, wrote a file). So the profile now hands it a tool. The tool is
a thin self-call to `POST /api/agents/{id}/builder/engine-reply` under the
caller's own credential: same owner check, same sanitizer, nothing written.
Fixture shape mirrors tests/test_agent_job_get_mcp.py.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Untitled", slug="untitled-x", status="draft")
    app = shared_app
    _RealAsyncClient = httpx.AsyncClient

    def _asgi_async_client(*args, **kwargs):
        return _RealAsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_async_client)
    import app.api.mcp_http as mcp_mod

    owner_token = create_access_token("owner1", "owner@test.com")
    other_token = create_access_token("other1", "other@test.com")

    def call_tool(name: str, *, as_token: str, **kwargs):
        token = mcp_mod._current_token.set(as_token)
        try:
            fn = getattr(mcp_mod, name)
            return asyncio.run(fn(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    return {
        "client": TestClient(app),
        "owner_token": owner_token,
        "other_token": other_token,
        "agent_id": agent_id,
        "call_tool": call_tool,
    }


def test_tool_is_registered_and_read_only():
    from app.api.mcp.foundation_tools import AGENT_PROFILE_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    assert "agent_builder_propose" in FOUNDATION_TOOL_NAMES
    assert "agent_builder_propose" in AGENT_PROFILE_TOOL_NAMES  # same router gate as its siblings


def test_owner_proposal_is_sanitized_and_echoed(env):
    body = env["call_tool"](
        "agent_builder_propose",
        as_token=env["owner_token"],
        agent_id=env["agent_id"],
        patch={"name": "Finance helper", "tone": "concise", "status": "ready", "knowledge": ["not-yours"]},
    )
    # `status` is never patchable; the foreign knowledge id is dropped and the
    # cleared list stays — exactly the REST route's answer.
    assert body["accepted"] == {"name": "Finance helper", "tone": "concise", "knowledge": []}
    assert any(s["key"] == "name" and s["known"] for s in body["slots"])
    assert "Save" in body["note"]


def test_plugin_ids_are_reported_unverified_not_accepted(env):
    """The tool has no picker list to check capability ids against; the page
    gates them on its own pass. Calling them accepted here would let the
    model tell the owner a capability is on when the panel dropped it."""
    body = env["call_tool"](
        "agent_builder_propose",
        as_token=env["owner_token"],
        agent_id=env["agent_id"],
        patch={"plugins": ["p-1"], "tone": "formal"},
    )
    assert body["accepted"] == {"tone": "formal"}
    assert body["unverified"] == {"plugins": ["p-1"]}
    assert "picker" in body["note"]


def test_nothing_is_written(env):
    env["call_tool"](
        "agent_builder_propose", as_token=env["owner_token"], agent_id=env["agent_id"], patch={"name": "Written?"}
    )
    r = env["client"].get(f"/api/v1/agents/{env['agent_id']}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    assert r.json()["name"] == "Untitled"


def test_a_non_owner_is_refused(env):
    with pytest.raises(Exception) as exc:
        env["call_tool"](
            "agent_builder_propose", as_token=env["other_token"], agent_id=env["agent_id"], patch={"name": "x"}
        )
    assert "40" in str(exc.value)  # 403/404 from the owner check, surfaced with its detail
