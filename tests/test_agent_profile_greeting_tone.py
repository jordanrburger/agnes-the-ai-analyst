"""#2823 / TEAG-208: what ``build_profile`` tells the agent about its own
tone and greeting (spec 2026-09-25-agent-builder-preview-pane-design §1, §7).

The tone line reaches the persona on every surface — it is the agent's own.
The greeting paragraph reaches it only where the user actually read the
greeting (ADR-PV-2): telling the model it said something the user never saw
misroutes the first turn. The surface test enumerates ``Surface`` so a new
value fails until it is placed on one side of the gate.
"""

from __future__ import annotations

import pytest

from app.chat import agent_profile
from app.chat.types import Surface

_GREETING = "What's the customer's company name?"
_ROLE = "Qualifies inbound leads for the sales desk"


def _agent_row(**overrides) -> dict:
    row = {
        "id": "agent-1",
        "slug": "sales-helper",
        "name": "Sales Helper",
        "description": "Helps qualify inbound leads.",
        "system_prompt": "You are a sales qualification assistant.",
        "role": _ROLE,
        "tone": "friendly",
        "greeting": _GREETING,
        "plugins_mode": "all",
        "connections_mode": "all",
        "tables_mode": "all",
        "memory_mode": "all",
    }
    row.update(overrides)
    return row


def _greeting_paragraph(greeting: str) -> str:
    return (
        "You opened this conversation with the following greeting, which the "
        f"user has already read: «{greeting}». Treat the user's first message "
        "as a reply to it."
    )


def _persona(row: dict, surface: Surface | str) -> str:
    profile = agent_profile.build_profile(row, surface=surface)
    assert profile is not None
    return profile.claude_md


_GREETING_SURFACES = {Surface.WEB}


@pytest.mark.parametrize("surface", list(Surface))
def test_greeting_paragraph_only_where_the_greeting_is_shown(surface):
    md = _persona(_agent_row(), surface)
    if surface in _GREETING_SURFACES:
        assert _greeting_paragraph(_GREETING) in md
    else:
        assert "You opened this conversation" not in md
        assert _GREETING not in md


@pytest.mark.parametrize("greeting", ["", "   \n", None])
def test_no_greeting_paragraph_for_a_blank_greeting(greeting):
    md = _persona(_agent_row(greeting=greeting), Surface.WEB)
    assert "You opened this conversation" not in md


@pytest.mark.parametrize("surface", list(Surface))
def test_tone_line_on_every_surface(surface):
    assert "\n\nTone: friendly.\n" in _persona(_agent_row(), surface)


@pytest.mark.parametrize("surface", list(Surface))
def test_role_never_enters_the_persona(surface):
    assert _ROLE not in _persona(_agent_row(), surface)
