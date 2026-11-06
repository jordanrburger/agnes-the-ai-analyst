from __future__ import annotations

from app import switches
from app.chat import agent_profile
from app.chat.types import Surface
from tests.test_agent_profile_spawn import _agent_row
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md

HEADING = "## How to answer"


def test_the_how_to_answer_section_renders_only_while_the_switch_is_on(monkeypatch):
    assert HEADING not in _rendered_server_default_claude_md(is_sandbox=True)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "short_answers" or real(name))
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=True)
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=False)


def test_an_agent_with_its_own_instructions_gets_the_rule_only_while_the_switch_is_on(monkeypatch):
    row = _agent_row(system_prompt="You write poems.")
    assert HEADING not in agent_profile.build_profile(row, surface=Surface.WEB).claude_md
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "short_answers" or real(name))
    assert agent_profile.RESPONSE_STYLE_RAILS in agent_profile.build_profile(row, surface=Surface.WEB).claude_md
