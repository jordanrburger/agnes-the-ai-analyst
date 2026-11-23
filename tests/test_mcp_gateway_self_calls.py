from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import yaml

from app.auth.jwt import create_access_token


@pytest.fixture
def split(tmp_path, monkeypatch, shared_app):
    pytest.importorskip("mcp", reason="mcp package not installed")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.safe_dump({"server": {"gateway_url": "http://gateway:8000"}})
    )

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    conn.close()
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="owner1", name="Support Bot", slug="support-bot")

    local = httpx.ASGITransport(app=shared_app)
    gateway: dict = {"hits": [], "app": None}

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host != "gateway":
            return await local.handle_async_request(request)
        gateway["hits"].append(request.url.path)
        if gateway["app"] is not None:
            return await httpx.ASGITransport(app=gateway["app"]).handle_async_request(request)
        return httpx.Response(200, json={"answer": "answered by the gateway", "session_id": None})

    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs.pop("verify", None)
        return real_client(*args, transport=httpx.MockTransport(route), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)

    from app.roles import reset_roles_cache

    def set_role(role: str) -> None:
        monkeypatch.setenv("AGNES_ROLE", role)
        reset_roles_cache()

    yield {"gateway": gateway, "set_role": set_role, "app": shared_app}
    reset_roles_cache()


def _ask(prompt: str = "hello"):
    import app.api.mcp_http as mcp_mod

    token = mcp_mod._current_token.set(create_access_token("owner1", "owner@test.com"))
    try:
        return asyncio.run(mcp_mod.agent_ask(slug="support-bot", prompt=prompt))
    finally:
        mcp_mod._current_token.reset(token)


def test_agent_ask_on_an_api_role_process_reaches_the_gateway(split):
    split["set_role"]("api")

    assert _ask()["answer"] == "answered by the gateway"
    assert split["gateway"]["hits"] == ["/api/v1/agents/support-bot/responses"]


def test_agent_ask_on_an_all_in_one_process_stays_local(split):
    split["set_role"]("all")

    with pytest.raises(httpx.HTTPStatusError, match="chat_disabled"):
        _ask()
    assert split["gateway"]["hits"] == []


def test_agent_ask_when_chat_is_off_on_the_gateway_still_answers_chat_disabled(split):
    split["set_role"]("api")
    split["gateway"]["app"] = split["app"]

    with pytest.raises(httpx.HTTPStatusError, match="chat_disabled"):
        _ask()
    assert split["gateway"]["hits"] == ["/api/v1/agents/support-bot/responses"]
