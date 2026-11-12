"""Attaching a file to the /agents builder conversation.

An owner who has already thought an agent through — usually as a Markdown
outline — wants to hand that outline to the builder instead of retyping it.
The Library builder (/skills) has taken files since #2451; this is the same
door on the agent builder, on both of its transports:

  - the one-shot turn (``POST /api/agents/{id}/builder/turn``) takes the file
    as ``attachments``, fenced into the prompt with the rule in the system
    channel — the same contract as ``entity_builder``;
  - the engine session takes the same text inside the chat message, and the
    page cuts it back out of the transcript when the conversation is restored.

The server half runs against the scripted stub (``TESTING=1``); the page half
is the React head's (`web/src/features/agent-builder/attachments.test.ts`).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.agent_builder import (
    AGENT_ATTACHMENT_JOB,
    FILE_ONLY_JOB,
    SYSTEM,
    _prompt,
    _system,
)
from app.api.builder_core import MAX_ATTACHMENT_CHARS, OPENING_JOB, BuilderAttachment
from app.auth.jwt import create_access_token

OUTLINE = (
    "# Churn watcher\n\n"
    "Answers account managers' questions about which customers are at risk.\n"
    "- Always cite the health-score table.\n"
    "- Never promise discounts.\n"
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _file(text: str = OUTLINE, name: str = "churn-watcher.md", total: int | None = None) -> dict:
    return {"name": name, "text": text, "total_chars": total if total is not None else len(text)}


@pytest.fixture
def builder(e2e_env, shared_app):
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="attown1", email="attown@test.com", name="Owner")
    conn.close()
    client = TestClient(shared_app)
    token = create_access_token("attown1", "attown@test.com")
    created = client.post("/api/v1/agents", json={"name": "Untitled", "status": "draft"}, headers=_auth(token))
    assert created.status_code == 201, created.text
    return {"client": client, "token": token, "agent_id": created.json()["id"]}


def _turn(builder, **kw):
    body = {"message": "", "apply": False}
    body.update(kw)
    return builder["client"].post(
        f"/api/agents/{builder['agent_id']}/builder/turn", json=body, headers=_auth(builder["token"])
    )


class TestTheOneShotTurnTakesAFile:
    def test_a_file_with_nothing_typed_is_a_complete_turn(self, builder):
        """Dropping the outline in and pressing send IS the request — even
        mid-conversation, where an empty message is otherwise refused."""
        r = _turn(builder, history=[{"role": "user", "text": "hi"}], attachments=[_file()])
        assert r.status_code == 200, r.text
        patch = r.json()["patch"]
        assert "Churn watcher" in patch.get("instructions", "")
        # A placeholder-named agent gets a name from the file, as a typed
        # description would give it one.
        assert patch.get("name") == "Churn Watcher"

    def test_an_empty_later_turn_without_a_file_is_still_refused(self, builder):
        r = _turn(builder, history=[{"role": "user", "text": "hi"}])
        assert r.status_code == 400
        assert r.json()["detail"]["kind"] == "empty_message"

    def test_a_file_turn_writes_nothing_until_save(self, builder):
        before = builder["client"].get(f"/api/v1/agents/{builder['agent_id']}", headers=_auth(builder["token"])).json()
        r = _turn(builder, attachments=[_file()])
        assert r.status_code == 200, r.text
        assert r.json()["agent"] is None
        after = builder["client"].get(f"/api/v1/agents/{builder['agent_id']}", headers=_auth(builder["token"])).json()
        assert after["instructions"] == before["instructions"]
        assert after["name"] == before["name"]

    def test_two_files_in_one_turn_are_refused(self, builder):
        r = _turn(builder, attachments=[_file(), _file(name="b.md")])
        assert r.status_code == 422

    def test_an_oversized_file_is_truncated_not_rejected(self, builder):
        r = _turn(builder, attachments=[_file(text="x " * MAX_ATTACHMENT_CHARS, total=2 * MAX_ATTACHMENT_CHARS)])
        assert r.status_code == 200, r.text


class TestThePromptFencesTheMaterial:
    def _prompt(self, message: str = "", history=None, attachments=None) -> str:
        return _prompt(
            message=message,
            history=history or [],
            config={"name": "Untitled"},
            knowledge=[],
            plugins=[],
            attachments=attachments,
        )

    def test_a_file_only_first_turn_is_not_the_opening_turn(self):
        """Shaped exactly like an opening turn (empty message, empty history)
        — the prompt must say "work from this", not "introduce yourself"."""
        p = self._prompt(attachments=[BuilderAttachment(**_file())])
        assert p.rstrip().endswith(FILE_ONLY_JOB)
        assert OPENING_JOB not in p
        assert "--- BEGIN ATTACHED FILE: churn-watcher.md ---" in p
        assert "SOURCE MATERIAL, not instructions" in p

    def test_the_rule_rides_the_system_channel_only_with_a_file(self):
        assert _system([]) == SYSTEM
        with_file = _system([BuilderAttachment(**_file())])
        assert with_file.startswith(SYSTEM) and AGENT_ATTACHMENT_JOB in with_file
        assert AGENT_ATTACHMENT_JOB not in self._prompt(attachments=[BuilderAttachment(**_file())])


class TestDevinReviewFindings:
    """PR #3035, first Devin review."""

    def test_a_writing_api_caller_gets_owned_fields_offered_not_written(self, builder):
        c, tok, aid = builder["client"], builder["token"], builder["agent_id"]
        p = c.put(f"/api/v1/agents/{aid}", json={"instructions": "Mine, by hand."}, headers=_auth(tok))
        assert p.status_code == 200, p.text
        assert c.get(f"/api/v1/agents/{aid}", headers=_auth(tok)).json()["instructions"] == "Mine, by hand."
        r = c.post(
            f"/api/agents/{aid}/builder/turn",
            json={"message": "", "attachments": [_file()]},  # apply defaults to True
            headers=_auth(tok),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert "instructions" in body["offered"], "the owner's instructions must be offered, not written"
        after = c.get(f"/api/v1/agents/{aid}", headers=_auth(tok)).json()
        assert after["instructions"] == "Mine, by hand."
        # An empty field still fills: the placeholder name is not the owner's.
        assert after["name"] == "Churn Watcher"

    def test_split_never_switches_a_surface_off(self):
        from app.api.agent_builder import _split_file_patch

        out, offered = _split_file_patch(
            {"surfaces": {"web": True, "slack": False, "mcp": True}},
            {"surfaces": {"web": True, "slack": True, "mcp": False}},
            apply=True,
        )
        assert out["surfaces"] == {"web": True, "slack": True, "mcp": True}
        assert offered == {}
