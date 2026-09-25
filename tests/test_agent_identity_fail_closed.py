"""A forward on an agent's session never falls back to the owner's
authority when the agent behind the session cannot be resolved
(autonomous-coding-agents §A)."""

from __future__ import annotations

import pytest

from app.api import mcp_policy


def test_a_failed_session_lookup_raises_instead_of_meaning_no_agent(monkeypatch):
    import src.repositories as repos

    class _Broken:
        def get_session(self, session_id):
            raise RuntimeError("db down")

    monkeypatch.setattr(repos, "chat_session_repo", lambda: _Broken())
    with pytest.raises(mcp_policy.AgentIdentityUnavailable):
        mcp_policy.credential_agent_id({"id": "u_owner"}, chat_session_id="sess_1")


def test_no_session_claim_is_still_no_agent():
    assert mcp_policy.credential_agent_id({"id": "u_owner"}) is None


def test_a_session_without_an_agent_is_still_no_agent(monkeypatch):
    import src.repositories as repos

    class _Session:
        agent_id = None
        is_co_session = False

    class _Repo:
        def get_session(self, session_id):
            return _Session()

    monkeypatch.setattr(repos, "chat_session_repo", lambda: _Repo())
    assert mcp_policy.credential_agent_id({"id": "u_owner"}, chat_session_id="sess_1") is None


def test_the_passthrough_seam_answers_503(monkeypatch):
    from fastapi import HTTPException

    from app.api import mcp_passthrough

    def _boom(user, *, chat_session_id=None):
        raise mcp_policy.AgentIdentityUnavailable(chat_session_id)

    monkeypatch.setattr(mcp_passthrough, "credential_agent_id", _boom)

    class _Req:
        class state:
            chat_session_id = "sess_1"

    with pytest.raises(HTTPException) as exc:
        mcp_passthrough._resolve_agent_or_503({"id": "u_owner"}, _Req())
    assert exc.value.status_code == 503
    assert exc.value.detail == "agent_identity_unavailable"
