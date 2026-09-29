"""`src.agent_runs.fix_for` — every failure says what fixes it (scheduled-
agents UX plan, Task 11)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.agent_runs import FIX_ACTIONS, fix_for

ROOT = Path(__file__).resolve().parents[1]


def _builder_sections() -> set[str]:
    page = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
    m = re.search(r"collapsed = \{ ([^}]*) \};", page)
    assert m, "the builder's section list moved"
    own = set(re.findall(r"(\w+):", m.group(1)))
    autonomy = (ROOT / "app" / "web" / "static" / "js" / "agents_autonomy.js").read_text(encoding="utf-8")
    keys = re.search(r"var KEYS = \[([^\]]*)\]", autonomy)
    assert keys
    return own | set(re.findall(r"'(\w+)'", keys.group(1)))


def test_every_section_a_fix_links_to_exists_in_the_builder():
    sections = _builder_sections()
    for code, (kind, label, section) in FIX_ACTIONS.items():
        assert label, code
        if kind == "section":
            assert section in sections, f"{code} links to a builder section that does not exist: {section}"
        else:
            assert section is None, code


@pytest.mark.parametrize("code", sorted(FIX_ACTIONS))
def test_a_mapped_code_gives_its_own_step(code):
    fix = fix_for({"status": "failed", "error_code": code, "agent_id": "a1"})
    kind = FIX_ACTIONS[code][0]
    assert fix["kind"] in (kind, "conversation")
    if kind == "section":
        assert fix["href"].startswith("/agents?open=a1&section=")
    if kind in ("retry", "admin"):
        assert fix["href"] is None or fix["kind"] == "conversation"


def test_an_admin_cause_has_no_link():
    fix = fix_for({"status": "failed", "error_code": "daily_budget", "agent_id": "a1"})
    assert fix == {"kind": "admin", "label": fix["label"], "href": None}
    assert "admin" in fix["label"].lower()


def test_an_unknown_code_still_goes_somewhere():
    with_session = fix_for({"status": "failed", "error_code": "never_seen", "agent_id": "a1", "session_id": "s1"})
    assert with_session == {"kind": "conversation", "label": "Open the conversation", "href": "/chat?session=s1"}
    without = fix_for({"status": "failed", "error_code": "never_seen", "agent_id": "a1"})
    assert without == {"kind": "agent", "label": "Open the agent", "href": "/agents?open=a1"}


def test_a_question_is_answered_and_a_flagged_run_is_allowed():
    assert fix_for({"status": "needs_input", "session_id": "s1", "agent_id": "a1"})["href"] == "/chat?session=s1"
    flagged = fix_for({"status": "needs_attention", "agent_id": "a1"})
    assert flagged["href"] == "/agents?open=a1&section=approvals"


@pytest.mark.parametrize("status", ["succeeded", "running", "queued", "cancelled"])
def test_nothing_to_fix_for_a_run_that_is_not_asking(status):
    assert fix_for({"status": status, "agent_id": "a1"}) is None


def test_a_refused_tool_opens_the_approvals_list_on_it():
    fix = fix_for({"status": "needs_attention", "agent_id": "a1", "attention_tool": "mcp__agnes__artifact comment"})
    assert fix["href"] == "/agents?open=a1&section=approvals&tool=mcp__agnes__artifact%20comment"
    bare = fix_for({"status": "needs_attention", "agent_id": "a1"})
    assert bare["href"] == "/agents?open=a1&section=approvals"


def test_an_undelivered_approval_is_a_retry_not_an_approvals_fix():
    """`engine_approval_failed` is the approval DECISION failing to reach the
    engine (`kai_engine_provider`), not a tool that lacked approval."""
    fix = fix_for({"status": "failed", "error_code": "engine_approval_failed", "agent_id": "a1"})
    assert fix["kind"] == "retry" and fix["href"] is None


def test_the_denied_tool_is_recorded_only_for_a_flagged_run():
    from src.agent_runs import unattended_denied_tool

    result = {"unattended_denials": 1, "unattended_denied_tool": "write_file"}
    assert unattended_denied_tool(result, "needs_attention") == "write_file"
    assert unattended_denied_tool(result, "failed") is None
    assert unattended_denied_tool({"unattended_denied_tool": "unknown_tool"}, "needs_attention") is None


def test_link_parts_from_run_metadata_are_escaped():
    fix = fix_for({"status": "needs_input", "agent_id": "a1", "session_id": "s/1&x=2"})
    assert fix["href"] == "/chat?session=s%2F1%26x%3D2"
    agent = fix_for({"status": "failed", "error_code": "run_budget_exhausted", "agent_id": "a b"})
    assert agent["href"].startswith("/agents?open=a%20b&section=")
