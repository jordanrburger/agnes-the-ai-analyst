"""#2823 / TEAG-208 spec §8: the web form, the builder assistant and the MCP
propose tool say the same thing about which agent fields the agent sees.

``role`` is for the people choosing the agent and never reaches the model;
``tone`` is passed to it; the agent is told it opened with its ``greeting``
(``app/chat/agent_profile.py::build_profile``). Three surfaces describe these
fields to three audiences; this test pins one set of facts to all of them so
none can drift from what ``build_profile`` actually does.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.chat.profiles import AGENT_BUILDER_SLUG, get_profile

_ROOT = Path(__file__).resolve().parent.parent

#: The facts, as prose (builder-assistant glossary and MCP tool description).
_PROSE_FACTS = (
    "a one-line description for the people choosing the agent on cards and pickers — the agent never sees it",
    "one of concise, friendly, formal, playful and is passed to the agent",
    "the agent's first line to its users",
    "the agent is told it opened with it",
)

#: The same facts as the Identity section's field labels (``agents.html``).
_FORM_LABELS = (
    "Role <em>— one line, for people choosing the agent; the agent never sees it</em>",
    "Tone <em>— how the agent speaks</em>",
    "Greeting <em>— its first line; the agent knows it opened with it</em>",
)


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _propose_tool_docstring() -> str:
    tree = ast.parse((_ROOT / "app/api/mcp/foundation_tools.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "agent_builder_propose":
            doc = ast.get_docstring(node)
            assert doc, "agent_builder_propose lost its docstring (the MCP tool description)"
            return doc
    raise AssertionError("agent_builder_propose not found in app/api/mcp/foundation_tools.py")


@pytest.mark.parametrize("fact", _PROSE_FACTS)
def test_builder_assistant_glossary_states_the_fact(fact):
    profile = get_profile(AGENT_BUILDER_SLUG)
    assert profile is not None
    assert fact in _squash(profile.claude_md)


@pytest.mark.parametrize("fact", _PROSE_FACTS)
def test_mcp_propose_tool_description_states_the_fact(fact):
    assert fact in _squash(_propose_tool_docstring())


@pytest.mark.parametrize("label", _FORM_LABELS)
def test_identity_form_label_states_the_fact(label):
    html = (_ROOT / "app/web/templates/agents.html").read_text(encoding="utf-8")
    assert label in html
