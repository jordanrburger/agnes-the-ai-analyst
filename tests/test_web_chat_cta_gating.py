"""A call-to-action must not point at a feature this instance does not have.

On an instance with web chat switched off, the data-package page rendered
"Ask <brand>" plus one Start button per example question, and the
how-it-works page offered "Start a chat". All of them targeted ``/chat``,
which on such an instance redirects to ``/how-it-works#connect`` — so the
reader clicked a primary action and was silently moved somewhere else.

``can_chat`` (``router._compute_can_chat``) is the predicate the rail already
uses to decide whether to show a way to chat at all. These guard that the
detail macros and the how-it-works page use the same one.
"""

from __future__ import annotations

import pytest


def _render(seeded_app, template: str, **ctx) -> str:
    """Render a template fragment with an explicit ``can_chat``."""
    from app.web.router import templates

    return templates.get_template(template).render(**ctx)


@pytest.mark.parametrize("can_chat", [True, False])
def test_example_questions_link_only_when_chat_is_reachable(seeded_app, can_chat):
    from app.web.router import templates

    src = "{% import 'macros/_detail.html' as d with context %}{{ d.questions(['How many orders last week?']) }}"
    html = templates.env.from_string(src).render(can_chat=can_chat)

    # The question itself survives either way — it is useful as a prompt to
    # copy even where there is no web chat.
    assert "How many orders last week?" in html
    assert ('href="/chat' in html) is can_chat, (
        "example question is a link to /chat" if not can_chat else "example question lost its link"
    )


@pytest.mark.parametrize("can_chat", [True, False])
def test_ask_button_renders_only_when_chat_is_reachable(seeded_app, can_chat):
    from app.web.router import templates

    src = "{% import 'macros/_detail.html' as d with context %}{{ d.ask_agnes('Tell me about this') }}"
    html = templates.env.from_string(src).render(can_chat=can_chat)
    assert ("/chat" in html) is can_chat
    if not can_chat:
        assert html.strip() == "", "the Ask button has no content of its own to keep"




