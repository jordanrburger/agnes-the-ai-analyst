"""`src.agent_runs.fix_for` — every failure says what fixes it (scheduled-
agents UX plan, Task 11)."""

from __future__ import annotations

import re
from pathlib import Path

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


def test_a_refused_tool_opens_the_approvals_list_on_it():
    fix = fix_for({"status": "needs_attention", "agent_id": "a1", "attention_tool": "mcp__agnes__artifact comment"})
    assert fix["href"] == "/agents?open=a1&section=approvals&tool=mcp__agnes__artifact%20comment"
    bare = fix_for({"status": "needs_attention", "agent_id": "a1"})
    assert bare["href"] == "/agents?open=a1&section=approvals"


def test_link_parts_from_run_metadata_are_escaped():
    fix = fix_for({"status": "needs_input", "agent_id": "a1", "session_id": "s/1&x=2"})
    assert fix["href"] == "/chat?session=s%2F1%26x%3D2"
    agent = fix_for({"status": "failed", "error_code": "run_budget_exhausted", "agent_id": "a b"})
    assert agent["href"].startswith("/agents?open=a%20b&section=")
