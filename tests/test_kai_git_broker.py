"""Kai-engine half of the git broker (§D): the `git` egress ticket from
`/api/kai/tickets` and the `sandbox_profile.git` claim flag.

Both appear only when the session's agent holds a git credential; the vault is
Postgres-only, so its answer is faked at `src.agent_credentials.agent_git_hosts`
(the one read both call through).
"""

from __future__ import annotations

import uuid

import pytest

from tests.test_kai_host import _claims, _mint_agent_session, chat_grant, kai_env, kai_secrets  # noqa: F401


@pytest.fixture
def git_holder(monkeypatch):
    """Agents whose id is in the returned set hold a github.com credential."""
    import src.agent_credentials as creds

    holders: set[str] = set()
    monkeypatch.setattr(creds, "agent_git_hosts", lambda aid: ["github.com"] if aid in holders else [])
    return holders


def _agent_of(credential: str) -> str:
    from src.repositories import chat_session_repo, ticket_repo

    session_id = ticket_repo().resolve(credential)["session_id"]
    return chat_session_repo().get_session(session_id).agent_id


def test_tickets_include_git_for_an_agent_with_a_git_credential(seeded_app, kai_env, git_holder):  # noqa: F811
    from src.repositories import ticket_repo

    credential = _mint_agent_session(seeded_app, {"name": "Coder", "slug": f"coder-{uuid.uuid4().hex[:6]}"})
    git_holder.add(_agent_of(credential))
    payload = seeded_app["client"].post("/api/kai/tickets", headers={"Authorization": f"Bearer {credential}"}).json()
    assert isinstance(payload.get("git"), str) and payload["git"]
    assert ticket_repo().resolve(payload["git"])["scope"] == "kai_git"


def test_tickets_omit_git_without_a_git_credential(seeded_app, kai_env, git_holder):  # noqa: F811
    credential = _mint_agent_session(seeded_app, {"name": "Coder", "slug": f"coder-{uuid.uuid4().hex[:6]}"})
    payload = seeded_app["client"].post("/api/kai/tickets", headers={"Authorization": f"Bearer {credential}"}).json()
    assert "git" not in payload
    assert "llm" in payload


def test_claim_carries_git_alone_for_an_agent_without_a_profile(seeded_app, kai_secrets, git_holder):  # noqa: F811
    from app.api.kai import mint_engine_session_token
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    git_holder.add("agent-git")
    s = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id="agent-git"
    )
    token, _ = mint_engine_session_token("analyst@test.com", s.id)
    assert _claims(token)["sandbox_profile"] == {"git": True}


def test_claim_merges_git_into_an_existing_profile(seeded_app, kai_secrets, git_holder, monkeypatch):  # noqa: F811
    import app.agent_execution_policy as policy
    from app.api.kai import mint_engine_session_token
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    monkeypatch.setattr(policy, "load_effective_profile", lambda aid, *, strict=False: {"max_turns": 5})
    git_holder.add("agent-git2")
    s = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id="agent-git2"
    )
    token, _ = mint_engine_session_token("analyst@test.com", s.id)
    assert _claims(token)["sandbox_profile"] == {"allow_out": [], "max_turns": 5, "git": True}


def test_claim_has_no_git_flag_without_a_credential(seeded_app, kai_secrets, git_holder):  # noqa: F811
    from app.api.kai import mint_engine_session_token
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    s = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id="agent-none"
    )
    token, _ = mint_engine_session_token("analyst@test.com", s.id)
    assert "sandbox_profile" not in _claims(token)
