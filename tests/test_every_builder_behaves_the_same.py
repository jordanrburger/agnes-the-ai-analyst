"""One set of rules for the builder conversation, on every builder.

A chip is a command whose effect cannot be known until after the click. Three
of the five builders used to fire a turn on click, and all five replaced their
page-authored starters with the MODEL's follow-up suggestions after every turn
— "Make it stricter about numbers", aimed at work that already existed.

The rule now, everywhere:

  - the only chips are the page's own STARTERS, written by us;
  - they show only before the author has said anything;
  - clicking one FILLS the message box, it never sends;
  - the turn schema does not ask the model for suggestions at all.

And a turn in flight can always be got out of: Send becomes Stop, and stopping
is the author's own doing rather than an error reported back at them.

This file is the ratchet. A new builder that skips any part of it fails here
rather than shipping a sixth dialect.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

#: Every surface with a builder conversation, and the root it pre-fills into.
BUILDERS = {
    "skills": ROOT / "app/web/templates/skills.html",
    "agents": ROOT / "app/web/templates/agents.html",
    "semantic model": ROOT / "app/web/templates/semantic_model_builder.html",
    "MCP source": ROOT / "app/web/static/js/components/mcp_builder.js",
    "data package": ROOT / "app/web/static/js/components/package_drawer.js",
}

#: Every turn endpoint behind them.
ADAPTERS = {
    "skills": ROOT / "app/api/entity_builder.py",
    "agents": ROOT / "app/api/agent_builder.py",
    "semantic model": ROOT / "app/api/semantic_model_builder.py",
    "MCP source": ROOT / "app/api/mcp_builder.py",
    "data package": ROOT / "app/api/package_builder.py",
}


@pytest.fixture(scope="module")
def shell() -> str:
    return (ROOT / "app/web/static/js/components/builder_shell.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_a_chip_click_fills_the_box_and_does_not_send(name):
    """The failure this prevents is one click rewriting a half-finished brief
    with a sentence the author never read in full."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert "prefillComposer" in src, f"{name}: a chip click does not pre-fill"
    for firing in ("sendTurn(t.getAttribute('data-ag-chip'))",
                   "sendBuilderTurn(t.closest('[data-ag-chip]').getAttribute('data-ag-chip'))"):
        assert firing not in src, f"{name}: a chip still fires a turn on click"


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_the_model_never_writes_a_chip(name):
    """`convChips` was the variable each page filled from `body.suggestions`.
    Its absence is the check: a starter list is page-authored and named so."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert "convChips" not in src, (
        f"{name}: the model's follow-up suggestions are being rendered as chips again"
    )
    assert "body.suggestions" not in src, f"{name}: reads suggestions off the turn"


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_starters_stand_down_once_the_author_has_spoken(name):
    """Starters describe a thing that does not exist yet. Mid-conversation they
    offer to start over on top of real work."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert "startersApply()" in src or "authorHasSpoken()" in src, (
        f"{name}: nothing withdraws the starters once the conversation begins"
    )


@pytest.mark.parametrize("name", sorted(ADAPTERS))
def test_the_turn_does_not_ask_for_suggestions(name):
    """Three sentences of schema a turn, for a control nothing renders."""
    src = ADAPTERS[name].read_text(encoding="utf-8")
    assert '"suggestions": {' not in src, f"{name}: the turn schema still asks for chips"
    assert "SUGGESTIONS_DESCRIPTION" not in src


def test_the_shell_promises_the_pre_fill_to_everyone(shell):
    """The accessible name says the button fills the box. It was opt-in while
    three builders still sent on click; with all five pre-filling, an opt-in
    only leaves room for the next one to forget."""
    assert "o.prefillChips ?" not in shell
    assert 'aria-label="Put \\u201c' in shell


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_a_turn_in_flight_can_be_got_out_of(name):
    """While a turn runs, Send becomes Stop — one control in the corner the
    author is already looking at. Every builder routes through
    ``BuilderShell.turn``, so every one of them CAN abort; four of the five
    simply never offered it, leaving a spinner and no way back."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    # The composer's `busy` state is the one that shows Stop (it used to take
    # a separate `stoppable` flag, which a page could forget).
    assert "convBusy ? 'busy'" in src, f"{name}: a turn in flight cannot be stopped"
    assert "stoppable" not in src, f"{name}: still passes the retired `stoppable` option"
    assert "data-ag-stop" in src, f"{name}: nothing answers the Stop button"
    assert "BuilderShell.abortTurn()" in src, f"{name}: Stop does not abort the turn"


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_stopping_is_not_reported_back_as_a_failure(name):
    """The author pressed it. A red "Stopped. Nothing was changed." under the
    transcript reads as something going wrong; the composer coming alive with
    their message back in it already says everything."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert ".kind === 'stopped') convErr = null;" in src, (
        f"{name}: a deliberate stop is rendered as an error"
    )


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_the_pane_says_what_the_thing_is(name):
    """The greeting says what to TYPE. A first-time author's harder question is
    what the thing they are making actually is, and the semantic-model builder
    was the only pane that never answered it."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert "about:" in src, f"{name}: the conversation never explains what it is building"
    assert "BuilderShell.about({" in src, f"{name}: rolls its own explainer instead of the shared one"


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_replies_render_as_markdown_and_the_authors_words_do_not(name):
    """The assistant's replies read the same on every builder as in /chat —
    headings, lists, code through the one sanitizer — and the author's own
    rows stay the text they typed. One helper decides which is which, so a
    page cannot render one pane's replies raw and another's as markdown."""
    src = BUILDERS[name].read_text(encoding="utf-8")
    assert "BuilderShell.replies(" in src, f"{name}: its replies are rendered as raw escaped text"


def test_the_replies_helper_marks_assistant_rows_only(shell):
    body = shell.split("function replies(rows) {")[1].split("\n  }")[0]
    assert "m.role === 'assistant' ? Object.assign({ markdown: true }, m) : m" in body
    assert "replies: replies," in shell
