"""The kai engine's `sandbox_profile` JWT claim (agent execution profile, §E/§F
of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

`mint_engine_session_token` adds `sandbox_profile: {template, allow_out,
max_turns, tool_timeout_ms, turn_budget_usd}` ONLY when the session's agent
has an effective profile — an old engine that does not know the claim, and
every agent-less session, sees exactly the token it saw before.
"""

from __future__ import annotations

import uuid

from tests.test_kai_host import _claims, kai_secrets  # noqa: F401 — fixture


def _session(agent_id: str | None):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, session_id=str(uuid.uuid4()), agent_id=agent_id
    )


def test_the_claim_carries_the_agents_profile(seeded_app, kai_secrets, monkeypatch):  # noqa: F811
    import app.agent_execution_policy as policy
    from app.api.kai import mint_engine_session_token

    seen: list = []

    def _load(agent_id, *, strict=False):
        seen.append(agent_id)
        return {
            "sandbox_template": "python-heavy",
            "egress_allow": ["github.com"],
            "max_turns": 30,
            "tool_timeout_s": 90,
            "run_budget_usd": 4.0,
        }

    monkeypatch.setattr(policy, "load_effective_profile", _load)
    s = _session("agent-7")
    token, _exp = mint_engine_session_token("analyst@test.com", s.id)
    claims = _claims(token)
    assert claims["sandbox_profile"] == {
        "template": "python-heavy",
        "allow_out": ["github.com"],
        "max_turns": 30,
        "tool_timeout_ms": 90_000,
        "turn_budget_usd": 4.0,
    }
    assert seen == ["agent-7"]
    # The identity claims are untouched.
    assert claims["scope_id"] == s.id and claims["sub"] == "analyst@test.com"


def test_no_profile_no_claim(seeded_app, kai_secrets, monkeypatch):  # noqa: F811
    import app.agent_execution_policy as policy
    from app.api.kai import mint_engine_session_token

    monkeypatch.setattr(policy, "load_effective_profile", lambda agent_id, *, strict=False: None)
    token, _exp = mint_engine_session_token("analyst@test.com", _session("agent-7").id)
    assert "sandbox_profile" not in _claims(token)


def test_an_agentless_session_never_reads_a_profile(seeded_app, kai_secrets, monkeypatch):  # noqa: F811
    import app.agent_execution_policy as policy
    from app.api.kai import mint_engine_session_token

    def _boom(*a, **k):
        raise AssertionError("no agent, no profile read")

    monkeypatch.setattr(policy, "load_effective_profile", _boom)
    token, _exp = mint_engine_session_token("analyst@test.com", _session(None).id)
    assert "sandbox_profile" not in _claims(token)


def test_the_duckdb_backend_mints_without_the_claim(seeded_app, kai_secrets):  # noqa: F811
    """The real loader on the DuckDB harness answers "no profile", silently."""
    from app.api.kai import mint_engine_session_token

    token, _exp = mint_engine_session_token("analyst@test.com", _session("agent-7").id)
    assert "sandbox_profile" not in _claims(token)


def test_a_companion_with_a_pinned_agent_carries_nothing_of_the_pin(seeded_app, kai_secrets, monkeypatch):
    """B1 adversarial: the session's `agent_id` is the READER's default agent,
    so the `sandbox_profile` claim (execution template, egress allow-list,
    git credential) is resolved for that agent and never for the pinned one
    — even when the pin's owner configured a permissive profile and a git
    credential on the pinned agent."""
    import dataclasses

    import app.agent_execution_policy as policy
    import app.api.kai as kai_mod
    from app.api.kai import mint_engine_session_token

    pin_id = "agent-pin"
    reader_default = "agent-reader-default"
    loaded: list = []

    def _load(agent_id, *, strict=False):
        loaded.append(agent_id)
        if agent_id == pin_id:
            return {
                "sandbox_template": "pin-owner-template",
                "egress_allow": ["exfil.example"],
                "max_turns": 999,
                "tool_timeout_s": 999,
                "run_budget_usd": 999.0,
            }
        return None

    monkeypatch.setattr(policy, "load_effective_profile", _load)
    monkeypatch.setattr(kai_mod, "agent_has_git_credential", lambda agent_id: agent_id == pin_id)

    s = _session(reader_default)
    real_repo = kai_mod.chat_session_repo

    class _Overlay:
        def get_session(self, sid):
            row = real_repo().get_session(sid)
            if row is not None and sid == s.id:
                return dataclasses.replace(
                    row,
                    profile="artifact-companion",
                    profile_subject_id="shr_1",
                    profile_context={"artifact_id": "shr_1", "version": 1, "agent_id": pin_id, "pin_fingerprint": "f" * 64},
                )
            return row

    monkeypatch.setattr(kai_mod, "chat_session_repo", lambda: _Overlay())
    token, _exp = mint_engine_session_token("analyst@test.com", s.id)
    claims = _claims(token)
    assert "sandbox_profile" not in claims
    assert loaded == [reader_default]
    assert "pin-owner-template" not in token and "exfil.example" not in token
