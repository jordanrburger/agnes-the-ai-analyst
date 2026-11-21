from __future__ import annotations

from src.agent_tool_preflight import ToolsetOut, connections_scope, snapshot_from_toolset, toolset_prompt_section


def _limited(name: str, source: str, code: str, message: str = "", remedy: str = "") -> dict:
    return {
        "tool_id": f"{source}.{name}",
        "name": name,
        "source_id": source.lower(),
        "source_name": source,
        "code": code,
        "message": message,
        "remedy": remedy,
    }


def _snapshot(limited: list[dict]) -> dict:
    return {"tools_check": "ok", "tools_unavailable": [], "tools_limited": limited, "tools_hidden_unavailable": 0}


def test_sign_in_notes_are_grouped_per_connection_and_fit_the_surface():
    slack = [
        _limited(f"slack_{i}", "Slack", "credential_missing", "You are not signed in to Slack.", "Connect Slack.")
        for i in range(12)
    ]
    chat = toolset_prompt_section(_snapshot(slack), chat_cards=True)
    assert chat.count("You are not signed in to Slack.") == 1
    assert "- Slack, 12 tools (`slack_0`, `slack_1`, `slack_2`, `slack_3`, `slack_4` and 7 more)" in chat
    assert "`slack_5`" not in chat and "Connect Slack." not in chat
    assert "the chat shows them a card to connect it" in chat and "send their message again" in chat
    elsewhere = toolset_prompt_section(_snapshot(slack[:1]))
    assert "card" not in elsewhere and "Connect Slack." in elsewhere
    assert "connect it on their Connections page" in elsewhere
    twins = [
        {**_limited("a", "Slack", "credential_missing", "Not signed in."), "source_id": "slack-eu"},
        {**_limited("b", "Slack", "credential_missing", "Not signed in."), "source_id": "slack-us"},
    ]
    assert toolset_prompt_section(_snapshot(twins)).count("- Slack, 1 tool") == 2


def test_refused_and_other_limited_tools_get_their_own_guidance():
    section = toolset_prompt_section(
        _snapshot(
            [_limited(f"write_{i}", "Linear", "mutating_not_allowed", "Changes data.") for i in range(8)]
            + [_limited("run", "Runner", "owner_credential_missing", "Owner's account is not connected.")]
        )
    )
    assert "Refused on this run" in section and "do not call them" in section and "drafting the change" in section
    assert all(f"`write_{i}`" in section for i in range(8))
    assert "Limited (listed, but a call may be refused)" in section and "card to connect" not in section
    assert toolset_prompt_section(_snapshot([])) == ""


def test_scope_follows_the_agent_and_rides_the_snapshot():
    assert connections_scope({"connections_mode": "all"}) == "all"
    assert connections_scope({"is_default": True, "connections_mode": "selected"}) == "all"
    assert connections_scope({}) == "selected"
    assert connections_scope(None) is None
    toolset = ToolsetOut(engine="docker", surface="interactive", checked_at="2026-11-21T00:00:00+00:00", check="ok")
    assert snapshot_from_toolset(toolset, scope="all")["tools_scope"] == "all"
    assert snapshot_from_toolset(toolset)["tools_scope"] is None


def test_a_missing_owner_login_is_not_the_persons_to_fix(monkeypatch):
    import app.api.mcp_policy as policy
    from app.api.mcp_policy import CallerAuthority, PerUserCredentialMissing, passthrough_forward_verdict

    def missing(*_a, **_k):
        raise PerUserCredentialMissing("Slack", "slack")

    monkeypatch.setattr(policy, "enforce_source_url_runtime_policy", lambda source: None)
    monkeypatch.setattr(policy, "enforce_per_user_credential", missing)
    source = {"id": "slack", "enabled": True}
    shared = CallerAuthority(user_id="owner", driven_by_non_owner=True, driver_user_id="dana")
    monkeypatch.setattr(policy, "enforce_personal_sign_in", lambda *_a: "owner")
    assert passthrough_forward_verdict({}, source, shared, "agent").code == "owner_credential_missing"
    monkeypatch.setattr(policy, "enforce_personal_sign_in", lambda *_a: "dana")
    assert passthrough_forward_verdict({}, source, shared, "agent").code == "credential_missing"
    own = CallerAuthority(user_id="owner")
    monkeypatch.setattr(policy, "enforce_personal_sign_in", lambda *_a: "owner")
    assert passthrough_forward_verdict({}, source, own, "agent").code == "credential_missing"


def test_the_general_chat_is_named_after_the_brand_on_connection_cards():
    from app.instance_config import get_instance_brand_short
    from app.services.chat_connections import agent_display_name

    assert agent_display_name({"name": "Default", "is_default": True}) == get_instance_brand_short()
    assert agent_display_name({"name": "Support desk"}) == "Support desk"
    assert agent_display_name(None) is None
