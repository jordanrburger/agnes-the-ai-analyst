from __future__ import annotations

from app.chat import agent_profile
from app.chat.types import Surface
from src.claude_md import _with_how_to_talk_rule
from src.how_to_talk import HOW_TO_TALK, HOW_TO_TALK_ONE_MESSAGE
from tests.test_agent_profile_spawn import _agent_row
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md


def test_the_workspace_prompt_always_carries_how_to_talk():
    for is_sandbox in (True, False):
        rendered = _rendered_server_default_claude_md(is_sandbox=is_sandbox)
        assert HOW_TO_TALK in rendered
        assert "## How to answer" not in rendered
        assert _with_how_to_talk_rule(rendered) == rendered


def test_an_agent_gets_the_progress_part_only_where_messages_show_on_their_own():
    row = _agent_row(system_prompt="You write poems.")
    assert HOW_TO_TALK in agent_profile.build_profile(row, surface=Surface.WEB).claude_md
    for surface in (Surface.SLACK_DM, Surface.API):
        prompt = agent_profile.build_profile(row, surface=surface).claude_md
        assert HOW_TO_TALK_ONE_MESSAGE in prompt and "### While you work" not in prompt
    tools_only = agent_profile.tool_runtime_prompt(row, user_email=None)
    assert HOW_TO_TALK_ONE_MESSAGE in tools_only

