"""/agents — the TCRD-283 leftovers: nothing offered that does not work yet, a
person told BEFORE building that they cannot chat, Back returning to the list,
and the selected tone announced to assistive tech.

Markup-level contracts on `agents.html` (its views render from the page's own
inline script, as this page's other suites already assume) plus rendered
checks of the chat-access notice, which is the one server-side part.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _fn(markup: str, name: str) -> str:
    block = re.search(rf"function {name}\((?:[^)]*)\) \{{(.*?)\n  \}}\n", markup, re.DOTALL)
    assert block, f"{name} not found"
    return block.group(1)


# ─── surfaces: honest labels, caveat first ───────────────────────────────────


# ─── tone chips announce their state ─────────────────────────────────────────


# ─── the builder is a place: Back returns to the list ────────────────────────


def test_deleting_the_open_agent_leaves_no_history_entry_naming_it(markup):
    """`pushBuilderUrl` made the open builder part of browser state, but the
    delete handler cleared `currentId` by hand and never touched the URL — so
    the address kept naming a deleted agent, and Back could walk onto that
    entry between two later builder entries. popstate finds no such agent and
    returns, leaving whatever is on screen under the wrong URL.

    Delete goes out through `closeBuilder` now, and REPLACES rather than
    pushes: an agent that no longer exists is not a place to go back to."""
    assert "deleteAgent(a.id, { confirm: true })" in _fn(markup, "builderMenuActions"), (
        "the builder's Delete no longer goes through the shared delete"
    )
    delete = _fn(markup, "performDelete")
    assert "closeBuilder({ replaceUrl: true });" in delete, (
        "deleting the open agent must leave the builder through the history-aware path"
    )
    assert "currentId = null; baseline = null; isNewAgent = false;" not in delete, (
        "the hand-rolled state clear is what skipped the URL update"
    )
    assert "deleteAgent(id, { confirm: true })" in _fn(markup, "wireCardMenus"), (
        "the card menu's Delete must ask first and use the same function"
    )
    replace = _fn(markup, "replaceListUrl")
    assert "history.replaceState({ agOpen: null }" in replace
    assert "url.searchParams.delete('open');" in replace
    close = _fn(markup, "closeBuilder")
    assert "if (opts && opts.replaceUrl) replaceListUrl(); else pushListUrl();" in close


def test_back_from_the_builder_runs_the_same_exit_as_the_button(markup):
    handler = markup.split("window.addEventListener('popstate', function () {", 1)[1].split("\n  });", 1)[0]
    assert "leaveBuilder({ fromHistory: true }).then(function (closed) {" in handler, (
        "Back must ask the same unsaved-changes question the button asks, and WAIT for the answer"
    )
    assert "if (!closed && currentId === stillOpen) pushBuilderUrl(stillOpen);" in handler, (
        "a refused exit re-enters the builder as a new entry; the list entry beneath is kept"
    )
    leave = _fn(markup, "leaveBuilder")
    assert "return Promise.resolve(true)" in leave and "return !!ok;" in leave


# ─── the chat-access notice, rendered ────────────────────────────────────────


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "text/html"}


def _enable_chat(client) -> None:
    """Enabled AND running — the runtime gates on `chat_manager`, not the flag."""
    from app.chat.config import ChatConfig

    client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    client.app.state.chat_manager = object()












# ─── saveAgent keeps the working copy's card in sync (review fix round 1, Minor 6) ──


def test_save_agent_refreshes_the_card_alongside_the_slug(markup):
    """`statusPill`/the Ready-Drafts split now read `a.card.status`, which
    only the server sets — the `data-ag-status` toggle mutates `a.status`
    locally and saves immediately (`renderList`/`headActionsHtml`'s own
    `a.status` reads are the LIVE, possibly-unsaved edit state, unaffected
    by this task). Without copying `updated.card` back onto the working
    copy the same way `updated.slug` already is, the pill would show the
    PRE-toggle state until a full reload."""
    body = _fn(markup, "saveAgent")
    assert "if (updated && updated.slug) a.slug = updated.slug;" in body
    assert "a.card = updated.card;" in body
    # ...without dropping the owner's `sharing` when the response lacks it (SA-09).
    assert "if (!a.card.sharing && prevSharing) a.card.sharing = prevSharing;" in body
    # The card copy must happen on the same success path as the slug copy,
    # not merely somewhere in the file.
    assert body.index("a.slug = updated.slug;") < body.index("a.card = updated.card;")


