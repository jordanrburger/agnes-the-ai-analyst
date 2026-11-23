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


def test_texting_style_swaps_how_to_answer_for_how_to_talk_in_the_web_chat(monkeypatch):
    row = _agent_row(system_prompt="You write poems.")
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name in ("short_answers", "texting_style") or real(name))
    web = agent_profile.build_profile(row, surface=Surface.WEB).claude_md
    assert agent_profile.TEXTING_STYLE_RAILS in web and agent_profile.RESPONSE_STYLE_RAILS not in web
    slack = agent_profile.build_profile(row, surface=Surface.SLACK_DM).claude_md
    assert agent_profile.RESPONSE_STYLE_RAILS in slack and agent_profile.TEXTING_STYLE_RAILS not in slack
    sandbox = _rendered_server_default_claude_md(is_sandbox=True)
    assert "## How to talk" in sandbox and HEADING not in sandbox
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=False)
