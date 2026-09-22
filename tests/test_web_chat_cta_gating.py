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


def test_how_it_works_hides_start_a_chat_when_chat_is_off(seeded_app):
    """The page chat-off users are REDIRECTED to must not offer chat."""
    c = seeded_app["client"]
    r = c.get("/how-it-works", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert r.status_code == 200
    # The seeded app has no chat_config, so can_chat is False here.
    assert "Start a chat" not in r.text, (
        "how-it-works still offers 'Start a chat' on an instance where /chat "
        "redirects back to how-it-works"
    )


def test_how_it_works_prose_does_not_promise_chat_when_it_is_off(seeded_app):
    """Gating the links is not enough — the surrounding claims have to go too.

    The card listing what this surface offers led with "Ask in chat", and the
    connect section called itself optional because "chat above already works".
    Both are false on an instance where /chat redirects back to this page, and
    a reader who cannot find the door concludes the product is broken rather
    than that the feature is off.
    """
    c = seeded_app["client"]
    r = c.get("/how-it-works", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert r.status_code == 200
    assert "Ask in chat" not in r.text
    assert "chat above already works" not in r.text
    # Third claim of the same kind, one section up: the knowledge lede said
    # everything granted is "reachable in chat here".
    assert "reachable in chat here" not in r.text
    # The non-chat half of each sentence survives — this is a narrowing, not a
    # deletion of the guidance.
    assert "your Library" in r.text
    assert "Pick your route below" in r.text


def test_how_it_works_keeps_the_chat_prose_where_chat_works(seeded_app):
    """The counterpart: with `can_chat` true every claim is back.

    Without this the three sentences could have been deleted outright rather
    than gated, and the suite above would have been just as green.
    """
    import unittest.mock as m

    with m.patch("app.web.router._compute_can_chat", lambda request, user: True):
        r = seeded_app["client"].get("/how-it-works", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert r.status_code == 200
    for claim in ("Ask in chat", "chat above already works", "reachable in chat here"):
        assert claim in r.text, f"the chat-on page lost {claim!r}"
