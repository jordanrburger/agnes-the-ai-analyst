from __future__ import annotations

from app import switches
from tests.test_chat_answer_provenance_and_charts import _rendered_server_default_claude_md

HEADING = "## When to ask, and how to offer choices"


def test_the_when_to_ask_section_renders_only_while_the_switch_is_on(monkeypatch):
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "quick_choices" and real(name))
    assert HEADING not in _rendered_server_default_claude_md(is_sandbox=True)
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "quick_choices" or real(name))
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=True)
    assert HEADING in _rendered_server_default_claude_md(is_sandbox=False)
