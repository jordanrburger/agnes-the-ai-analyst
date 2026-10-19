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

    def test_the_owners_tool_check_reaches_the_context_with_its_remedies(self, builder, monkeypatch):
        from app.api.agent_builder import TOOLSET_RULE, engine_context
        from src.agent_tool_preflight import ToolRowOut, ToolsetOut, toolset_text

        message, remedy = toolset_text("mutating_not_allowed", "google_gmail")
        seen = {}

        def fake(agent, *, evaluated_user_id, surface, viewer, **kw):
            seen.update(agent_id=agent["id"], user=evaluated_user_id, viewer=viewer)
            return ToolsetOut(
                engine="docker",
                surface=surface,
                checked_at="now",
                check="ok",
                tools=[
                    ToolRowOut(
                        tool_id="t1",
                        name="get_message",
                        source_id="s1",
                        source_name="google_gmail",
                        mutating=False,
                        status="available",
                    ),
                    ToolRowOut(
                        tool_id="t2",
                        name="create_draft",
                        source_id="s1",
                        source_name="google_gmail",
                        mutating=True,
                        status="unavailable",
                        code="mutating_not_allowed",
                        message=message,
                        remedy=remedy,
                    ),
                ],
            )

        monkeypatch.setattr("app.api.agent_builder.resolve_agent_toolset", fake)
        text = engine_context({"agent_id": builder["agent_id"]}, builder["owner_user"])
        assert seen == {"agent_id": builder["agent_id"], "user": "owner1", "viewer": "owner"}
        assert "Works (google_gmail): `get_message`" in text
        assert f"- `create_draft` (google_gmail), not available: {message} {remedy}" in text
        assert TOOLSET_RULE in text

    def test_a_failed_tool_check_is_named_rather_than_dropped(self, builder, monkeypatch):
        from app.api.agent_builder import engine_context

        def boom(*a, **kw):
            raise RuntimeError("catalog down")

        monkeypatch.setattr("app.api.agent_builder.resolve_agent_toolset", boom)
        text = engine_context({"agent_id": builder["agent_id"]}, builder["owner_user"])
        assert "The check failed, so which tools work is unknown" in text


class TestProfileContextRegistry:
    def test_render_delegates_to_the_agent_builder(self, builder):
        from app.chat.profile_context import render_profile_context

        text = render_profile_context("agent-builder", {"agent_id": builder["agent_id"]}, builder["owner_user"])
        assert builder["agent_id"] in text


def _reply(builder, text: str, token: str | None = None, **kw):
    return builder["client"].post(
        f"/api/agents/{builder['agent_id']}/builder/engine-reply",
        json={"text": text, **kw},
        headers=_auth(token or builder["owner"]),
    )


class TestEngineReply:
    def test_a_trailer_becomes_a_sanitized_patch_and_is_stripped_from_the_reply(self, builder):
        text = (
            "I set the name and a concise tone.\n\n"
            '```builder_patch\n{"name": "Finance helper", "tone": "concise", "status": "ready", '
            '"knowledge": ["not-yours"]}\n```\n'
            "```next_actions\n- Make it stricter about numbers\n- Add the HR handbook\n```\n"
        )
        r = _reply(builder, text)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reply"] == "I set the name and a concise tone."
        # `status` is dropped (never patchable); the foreign knowledge id is dropped
        # and the now-empty list stays — a cleared list is a legitimate patch,
        # exactly as on the one-shot path.
        assert body["patch"] == {"name": "Finance helper", "tone": "concise", "knowledge": []}
        assert body["engine"] == "engine"
        assert body["agent"] is None  # nothing was written
        assert body["suggestions"] == ["Make it stricter about numbers", "Add the HR handbook"]
        assert any(s["key"] == "name" and s["known"] for s in body["slots"])

    def test_nothing_is_written(self, builder):
        _reply(builder, '```builder_patch\n{"name": "Written?"}\n```')
        r = builder["client"].get(f"/api/v1/agents/{builder['agent_id']}", headers=_auth(builder["owner"]))
        assert r.status_code == 200
        assert r.json()["name"] == "Untitled"

    def test_a_reply_without_a_trailer_is_a_plain_reply(self, builder):
        r = _reply(builder, "Tell me who will use it.")
        assert r.status_code == 200
        assert r.json()["patch"] == {}
        assert r.json()["reply"] == "Tell me who will use it."

    def test_plugin_ids_are_gated_by_the_pages_candidates(self, builder):
        text = '```builder_patch\n{"plugins": ["p-1", "p-9"]}\n```'
        r = _reply(builder, text, plugin_candidates=[{"id": "p-1", "name": "One"}])
        assert r.json()["patch"] == {"plugins": ["p-1"]}

    def test_the_draft_the_page_sent_is_what_the_slots_are_computed_over(self, builder):
        r = _reply(builder, "ok", config={"role": "Answers finance questions in detail"})
        slots = {s["key"]: s["known"] for s in r.json()["slots"]}
        assert slots["role"] is True

    def test_a_non_owner_is_refused(self, builder):
        r = _reply(builder, "x", token=builder["other"])
        assert r.status_code in (403, 404)


class TestRestrictedPrincipals:
    """An agent session's own PAT (a frozen `AgentPrincipal`, not a dict) must
    be refused with 403 — never crash `_load_agent`'s owner check into a 500.
    The same guard the session route uses (`deny_principal`), on both builder
    routes and on the context renderer."""

    @staticmethod
    def _principal(agent_id: str):
        from app.auth.session_principal import AgentPrincipal

        return AgentPrincipal(
            session_id="sess-1",
            agent_id=agent_id,
            owner_user_id="owner1",
            owner_email="owner@test.com",
            intersection={},
        )

    def test_both_routes_answer_403(self, builder, shared_app):
        from app.auth.dependencies import get_current_user

        principal = self._principal(builder["agent_id"])
        shared_app.dependency_overrides[get_current_user] = lambda: principal
        try:
            r = builder["client"].post(f"/api/agents/{builder['agent_id']}/builder/engine-reply", json={"text": "x"})
            assert r.status_code == 403, r.text
            r2 = builder["client"].post(f"/api/agents/{builder['agent_id']}/builder/turn", json={"message": "x"})
            assert r2.status_code == 403, r2.text
        finally:
            shared_app.dependency_overrides.pop(get_current_user, None)

    def test_the_context_renderer_refuses_too(self, builder):
        from app.api.agent_builder import engine_context

        with pytest.raises(HTTPException) as exc:
            engine_context({"agent_id": builder["agent_id"]}, self._principal(builder["agent_id"]))
        assert exc.value.status_code == 403
