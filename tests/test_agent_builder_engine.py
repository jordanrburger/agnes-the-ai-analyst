"""The engine-backed builder: profile context, the reply parser, the endpoint.

The one-shot builder (tests/test_agent_builder_turns.py) proved two things:
what a turn writes is bounded, and the write goes through the ordinary PATCH.
The engine path keeps both by construction — it never writes — so what this
file pins is the rest: whose rights the session context is rendered with,
that a trailer is parsed and sanitized server-side, and that a non-owner is
refused the same way the turn endpoint refuses them.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def builder(e2e_env, shared_app):
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    repo = UserRepository(conn)
    repo.create(id="owner1", email="owner@test.com", name="Owner")
    repo.create(id="other1", email="other@test.com", name="Other")
    conn.close()
    client = TestClient(shared_app)
    owner = create_access_token("owner1", "owner@test.com")
    other = create_access_token("other1", "other@test.com")
    created = client.post("/api/v1/agents", json={"name": "Untitled", "status": "draft"}, headers=_auth(owner))
    assert created.status_code == 201, created.text
    return {
        "client": client,
        "owner": owner,
        "other": other,
        "owner_user": {"id": "owner1", "email": "owner@test.com", "is_admin": False},
        "other_user": {"id": "other1", "email": "other@test.com", "is_admin": False},
        "agent_id": created.json()["id"],
    }


class TestEngineContext:
    def test_renders_the_agent_and_its_draft(self, builder):
        from app.api.agent_builder import engine_context

        text = engine_context(
            {"agent_id": builder["agent_id"], "config": {"role": "Answers finance questions"}},
            builder["owner_user"],
        )
        assert builder["agent_id"] in text
        assert "Answers finance questions" in text  # the page's unsaved copy, not the row
        assert "## Knowledge sources this owner can ground the agent in" in text
        assert "builder_patch" in text  # the contract is restated next to the data

    def test_a_non_owner_gets_the_turn_endpoint_refusal(self, builder):
        from app.api.agent_builder import engine_context

        with pytest.raises(HTTPException) as exc:
            engine_context({"agent_id": builder["agent_id"]}, builder["other_user"])
        assert exc.value.status_code in (403, 404)

    def test_a_malformed_context_is_a_validation_error(self, builder):
        from pydantic import ValidationError

        from app.api.agent_builder import engine_context

        with pytest.raises(ValidationError):
            engine_context({"config": {}}, builder["owner_user"])  # no agent_id

    def test_only_patchable_keys_of_the_draft_reach_the_context(self, builder):
        from app.api.agent_builder import engine_context

        text = engine_context(
            {"agent_id": builder["agent_id"], "config": {"status": "ready", "role": "x"}},
            builder["owner_user"],
        )
        assert '"status"' not in text


class TestProfileContextRegistry:
    def test_agent_builder_takes_context(self):
        from app.chat.profile_context import profile_takes_context

        assert profile_takes_context("agent-builder") is True
        assert profile_takes_context("data-package-builder") is False
        assert profile_takes_context("nope") is False

    def test_render_delegates_to_the_agent_builder(self, builder):
        from app.chat.profile_context import render_profile_context

        text = render_profile_context("agent-builder", {"agent_id": builder["agent_id"]}, builder["owner_user"])
        assert builder["agent_id"] in text

    def test_render_refuses_a_profile_that_takes_none(self):
        from app.chat.profile_context import render_profile_context

        with pytest.raises(ValueError):
            render_profile_context("data-package-builder", {}, {"id": "u", "email": "u@x"})
