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


def _snapshot(limited: list[dict], unavailable: list[dict] | None = None, hidden: int = 0) -> dict:
    return {
        "tools_check": "ok",
        "tools_unavailable": unavailable or [],
        "tools_limited": limited,
        "tools_hidden_unavailable": hidden,
    }


def test_limited_tools_are_grouped_per_connection_and_reason():
    slack = [
        _limited(f"slack_{i}", "Slack", "credential_missing", "You are not signed in to Slack.", "Connect Slack.")
        for i in range(12)
    ]
    section = toolset_prompt_section(_snapshot(slack), chat_cards=True)
    assert section.count("You are not signed in to Slack.") == 1
    assert "- Slack, 12 tools (`slack_0`, `slack_1`, `slack_2`, `slack_3`, `slack_4` and 7 more)" in section
    assert "`slack_5`" not in section
    assert "Connect Slack." not in section
    assert "the chat shows them a card to connect it" in section
    assert "send their message again" in section
    assert "Do not mention a connection the request does not need" in section


def test_without_a_chat_card_the_agent_points_to_the_connections_page():
    slack = [_limited("read", "Slack", "credential_missing", "You are not signed in to Slack.", "Connect Slack.")]
    section = toolset_prompt_section(_snapshot(slack))
    assert "card" not in section
    assert "Connect Slack." in section
    assert "connect it on their Connections page" in section


def test_two_connections_with_one_name_stay_apart():
    twins = [
        {**_limited("a", "Slack", "credential_missing", "Not signed in."), "source_id": "slack-eu"},
        {**_limited("b", "Slack", "credential_missing", "Not signed in."), "source_id": "slack-us"},
    ]
    assert toolset_prompt_section(_snapshot(twins)).count("- Slack, 1 tool") == 2


def test_policy_refusals_are_separate_and_tell_the_agent_not_to_call_them():
    section = toolset_prompt_section(
        _snapshot(
            [
                _limited("create_issue", "Linear", "mutating_not_allowed", "This tool changes data."),
                _limited("list_issues", "Linear", "credential_missing", "You are not signed in to Linear."),
            ]
        )
    )
    assert "Refused on this run" in section
    assert "- Linear, 1 tool (`create_issue`): This tool changes data." in section
    assert "do not call them" in section and "drafting the change" in section
    assert "- Linear, 1 tool (`list_issues`): You are not signed in to Linear." in section


def test_every_refused_tool_is_named():
    blocked = [_limited(f"write_{i}", "Linear", "mutating_not_allowed", "Changes data.") for i in range(8)]
    section = toolset_prompt_section(_snapshot(blocked))
    assert all(f"`write_{i}`" in section for i in range(8))


def test_other_limited_reasons_keep_the_general_guidance():
    section = toolset_prompt_section(_snapshot([_limited("run", "Runner", "sign_in_unavailable", "Unknown.")]))
    assert "Limited (listed, but a call may be refused)" in section
    assert "A limited tool may work" in section
    assert "Refused on this run" not in section
    assert "card to connect" not in section


def test_nothing_to_say_is_no_section():
    assert toolset_prompt_section(_snapshot([])) == ""


def test_scope_follows_the_agents_connections_mode():
    assert connections_scope({"connections_mode": "all"}) == "all"
    assert connections_scope({"is_default": True, "connections_mode": "selected"}) == "all"
    assert connections_scope({"connections_mode": "selected"}) == "selected"
    assert connections_scope({}) == "selected"
    assert connections_scope(None) is None


def test_the_snapshot_carries_the_scope():
    toolset = ToolsetOut(engine="docker", surface="interactive", checked_at="2026-11-21T00:00:00+00:00", check="ok")
    assert snapshot_from_toolset(toolset, scope="all")["tools_scope"] == "all"
    assert snapshot_from_toolset(toolset)["tools_scope"] is None
