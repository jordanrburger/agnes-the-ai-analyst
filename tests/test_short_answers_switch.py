from __future__ import annotations

from app import switches
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md

HEADING = "## How to answer"


def test_the_how_to_answer_section_renders_only_while_the_switch_is_on(monkeypatch):
    assert HEADING not in _rendered_server_default_claude_md(is_sandbox=True)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "short_answers" or real(name))
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=True)
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=False)
