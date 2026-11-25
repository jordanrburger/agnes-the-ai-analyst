from __future__ import annotations

from app.chat import agent_profile
from app.chat.types import Surface
from src.claude_md import _with_how_to_talk_rule
from src.how_to_talk import HOW_TO_TALK
from tests.test_agent_profile_spawn import _agent_row
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md


def test_the_workspace_prompt_always_carries_how_to_talk():
    for is_sandbox in (True, False):
        rendered = _rendered_server_default_claude_md(is_sandbox=is_sandbox)
        assert HOW_TO_TALK in rendered
        assert "## How to answer" not in rendered
        assert _with_how_to_talk_rule(rendered) == rendered


def test_an_agent_with_its_own_instructions_gets_how_to_talk_on_every_surface():
    row = _agent_row(system_prompt="You write poems.")
    for surface in (Surface.WEB, Surface.SLACK_DM, Surface.API):
        assert HOW_TO_TALK in agent_profile.build_profile(row, surface=surface).claude_md


def test_a_saved_workspace_prompt_without_the_section_gets_it_appended():
    assert HOW_TO_TALK in _with_how_to_talk_rule("# Our own prompt\n")
