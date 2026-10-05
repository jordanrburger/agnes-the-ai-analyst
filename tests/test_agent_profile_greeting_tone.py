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


def test_greeting_surfaces_match_the_named_constant():
    """The test's own copy of the gate and the module's must agree, so moving
    a surface across the gate is a deliberate two-place edit."""
    assert agent_profile.GREETING_SURFACES == frozenset(_GREETING_SURFACES)


def test_surface_accepts_the_enum_string_value():
    assert _greeting_paragraph(_GREETING) in _persona(_agent_row(), "web")
    assert "You opened this conversation" not in _persona(_agent_row(), "api")


@pytest.mark.parametrize("greeting", ["", "   \n", None])
def test_no_greeting_paragraph_for_a_blank_greeting(greeting):
    md = _persona(_agent_row(greeting=greeting), Surface.WEB)
    assert "You opened this conversation" not in md


def test_greeting_paragraph_is_stripped_of_surrounding_whitespace():
    md = _persona(_agent_row(greeting=f"  {_GREETING}\n"), Surface.WEB)
    assert _greeting_paragraph(_GREETING) in md


@pytest.mark.parametrize("surface", list(Surface))
def test_tone_line_on_every_surface(surface):
    assert "\n\nTone: friendly.\n" in _persona(_agent_row(), surface)


@pytest.mark.parametrize("tone", ["", None])
def test_tone_defaults_to_concise(tone):
    assert "\n\nTone: concise.\n" in _persona(_agent_row(tone=tone), Surface.API)


def test_tone_missing_key_defaults_to_concise():
    row = _agent_row()
    del row["tone"]
    assert "\n\nTone: concise.\n" in _persona(row, Surface.API)


def test_order_instructions_then_tone_then_greeting_then_rails():
    md = _persona(_agent_row(), Surface.WEB)
    i_prompt = md.index("You are a sales qualification assistant.")
    i_tone = md.index("Tone: friendly.")
    i_greeting = md.index("You opened this conversation")
    i_rails = md.index(agent_profile.DATA_ACCESS_RAILS)
    assert md.startswith("You are a sales qualification assistant.")
    assert i_prompt < i_tone < i_greeting < i_rails


@pytest.mark.parametrize("surface", list(Surface))
def test_role_never_enters_the_persona(surface):
    assert _ROLE not in _persona(_agent_row(), surface)


def test_tone_and_greeting_alone_make_no_profile():
    """No instructions -> no persona, whatever tone/greeting say. An agent
    without a prompt keeps the full workspace rails (see build_profile)."""
    row = _agent_row(system_prompt="")
    assert agent_profile.build_profile(row, surface=Surface.WEB) is None


def test_surface_is_required():
    with pytest.raises(TypeError):
        agent_profile.build_profile(_agent_row())  # type: ignore[call-arg]


def test_unknown_surface_string_is_refused():
    with pytest.raises(ValueError):
        agent_profile.build_profile(_agent_row(), surface="carrier-pigeon")
