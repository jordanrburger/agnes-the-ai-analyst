"""`src.agent_runs.fix_for` — every failure says what fixes it (scheduled-
agents UX plan, Task 11)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from src.agent_runs import fix_for


def test_a_refused_tool_opens_the_agent_chat_with_a_request_to_allow_it():
    fix = fix_for({"status": "needs_attention", "agent_id": "a1", "attention_tool": "mcp__agnes__artifact comment"})
    assert fix["href"] == (
        "/agents?open=a1&section=approvals&tool=mcp__agnes__artifact%20comment"
        "&ask=Allow%20the%20tool%20mcp__agnes__artifact%20comment%20for%20your%20unattended%20runs."
        "%20Your%20last%20run%20stopped%20because%20it%20needed%20it."
    )
    bare = fix_for({"status": "needs_attention", "agent_id": "a1"})
    assert bare["href"] == (
        "/agents?open=a1&section=approvals"
        "&ask=Which%20tools%20do%20you%20need%20me%20to%20allow%20for%20your%20unattended%20runs%3F"
    )


def test_a_tool_name_with_an_ampersand_and_a_non_ascii_letter_is_encoded_once():
    tool = "send mail & más"
    fix = fix_for({"status": "needs_attention", "agent_id": "a1", "attention_tool": tool})
    query = parse_qs(urlsplit(fix["href"]).query)
    assert query["tool"] == [tool]
    assert query["section"] == ["approvals"]
    assert query["ask"][0].count(tool) == 1
    assert "%25" not in fix["href"]


def test_link_parts_from_run_metadata_are_escaped():
    fix = fix_for({"status": "needs_input", "agent_id": "a1", "session_id": "s/1&x=2"})
    assert fix["href"] == "/chat?session=s%2F1%26x%3D2"
    agent = fix_for({"status": "failed", "error_code": "run_budget_exhausted", "agent_id": "a b"})
    assert agent["href"].startswith("/agents?open=a%20b&section=")
    capped = fix_for({"status": "failed", "error_code": "budget_exhausted", "agent_id": "a b"})
    assert urlsplit(capped["href"]).path == "/chat"
    assert "the id a b." in parse_qs(urlsplit(capped["href"]).query)["q"][0]


def test_a_turn_stopped_at_the_tool_budget_opens_its_conversation():
    fix = fix_for({"status": "failed", "error_code": "tool_budget_stalled", "agent_id": "a1", "session_id": "s1"})
    assert fix["kind"] == "conversation"
    assert fix["href"] == "/chat?session=s1"
