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


def test_the_rollout_caveat_comes_before_the_toggles(markup):
    body = _fn(markup, "surfacesBody")
    assert body.index("ag-note") < body.index("SURFACE_DEFS.map"), (
        "the caveat used to sit under toggles already saying ✓ On"
    )
    assert "once publishing lands" not in markup
    assert "publishes nothing yet" in body


def test_a_non_base_surface_says_planned_never_on(markup):
    body = _fn(markup, "surfacesBody")
    assert "var label = d.base ? '✓ On' : (on ? '✓ Planned' : '+ Mark planned');" in body
    assert "'+ Enable'" not in body


def test_the_summary_and_the_card_count_only_the_surface_that_runs(markup):
    """The builder's summary names web chat as the one surface that runs. The
    CARD does not name it at all: it is true of every agent, so on a card it
    said nothing. The card's footer is three fixed slots — knowledge, tools,
    schedules — plus planned surfaces only when there are any, and a planned
    surface is still "planned", never "on"."""
    assert "'Web chat' + (planned ? ' · ' + planned + ' planned' : '')" in _fn(markup, "surfaceSummary")
    counts = _fn(markup, "agentCounts")
    assert "' · web chat'" not in counts, "the card restates a fact true of every agent"
    for key in ("'knowledge'", "'tools'", "'schedules'", "'planned'"):
        assert key in counts, f"the {key} slot is gone from the card footer"
    assert "if (planned)" in counts, "planned surfaces are a slot only when there are any"
    assert "' surface'" not in counts
    assert "is-zero" in counts, "a zero must stay visible, muted — not vanish"


# ─── tone chips announce their state ─────────────────────────────────────────


def test_tone_chips_carry_aria_pressed(markup):
    body = _fn(markup, "identityBody")
    assert "aria-pressed=\"' + (a.tone === t[0] ? 'true' : 'false') + '\"" in body
    css = (TEMPLATE.parents[1] / "static" / "css" / "builder.css").read_text(encoding="utf-8")
    assert '.ag-chip[aria-pressed="true"]' in css, "the pressed look must key off the attribute, not only the class"


# ─── the builder is a place: Back returns to the list ────────────────────────


def test_opening_the_builder_pushes_an_entry_and_leaving_pushes_the_list(markup):
    assert "if (!(opts && opts.fromHistory)) pushBuilderUrl(id);" in _fn(markup, "openBuilder")
    close = _fn(markup, "closeBuilder")
    assert "if (!(opts && opts.fromHistory)) {" in close
    assert "pushListUrl();" in close, "leaving the builder normally pushes the list entry"
    assert "history.pushState({ agOpen: id }" in markup
    assert "replaceState" not in _fn(markup, "pushBuilderUrl"), "a history entry the browser reached is never rewritten"
    assert "window.addEventListener('popstate'" in markup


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


def test_the_deep_link_params_are_still_consumed_on_boot(markup):
    # Pins that neighbouring suites rely on and this change must not move.
    for p in ("open", "new", "template", "from_template"):
        assert f"params.delete('{p}')" in markup


# ─── the chat-access notice, rendered ────────────────────────────────────────


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "text/html"}


def _enable_chat(client) -> None:
    """Enabled AND running — the runtime gates on `chat_manager`, not the flag."""
    from app.chat.config import ChatConfig

    client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    client.app.state.chat_manager = object()


def test_a_person_without_the_chat_grant_is_told_before_building(seeded_app_fresh):
    client = seeded_app_fresh["client"]
    _enable_chat(client)
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert "you cannot chat with them yet" in resp.text
    assert "Ask an admin to add you to a group that has chat" in resp.text
    # The Chat button itself is untouched — every card keeps it (decided).
    assert '\'<a class="cc-btn ag-chat" href="/chat?agent=' in resp.text


def test_a_person_with_the_chat_grant_sees_no_notice(seeded_app_fresh):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    client = seeded_app_fresh["client"]
    _enable_chat(client)
    everyone = user_groups_repo().get_by_name("Everyone")
    # Membership is a real row, not a virtual "everyone is in Everyone" (see
    # app/auth/access.py::_user_group_ids) — the seed puts nobody in it.
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="admin1")
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["analyst_token"]))
    assert resp.status_code == 200
    assert "cannot chat with them yet" not in resp.text
    assert "Chat is switched off" not in resp.text


def test_an_admin_is_not_warned_because_the_runtime_lets_them_through(seeded_app_fresh):
    """God-mode passes `can_access`, which is what the runtime enforces — so a
    warning here would contradict what happens on click."""
    client = seeded_app_fresh["client"]
    _enable_chat(client)
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["admin_token"]))
    assert resp.status_code == 200
    assert "cannot chat with them yet" not in resp.text


def test_when_chat_is_off_for_the_instance_the_notice_says_that_instead(seeded_app_fresh):
    from app.chat.config import ChatConfig

    client = seeded_app_fresh["client"]
    client.app.state.chat_config = ChatConfig(enabled=False)
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["analyst_token"]))
    assert resp.status_code == 200
    assert 'aria-label="Chat access"' in resp.text and "Nobody can talk to agents here until an admin turns it on." in resp.text
    assert "cannot chat with them yet" not in resp.text


def test_enabled_but_not_started_chat_reads_as_not_running_not_as_a_grant_problem(seeded_app_fresh):
    """Startup can leave the flag on and the manager absent; every chat call
    then 503s. Telling a granted person to ask for a grant would send them to
    the wrong door."""
    from app.chat.config import ChatConfig

    client = seeded_app_fresh["client"]
    client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    client.app.state.chat_manager = None
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["admin_token"]))
    assert resp.status_code == 200
    assert 'aria-label="Chat access"' in resp.text and "Nobody can talk to agents here until an admin turns it on." in resp.text
    assert "cannot chat with them yet" not in resp.text


def test_on_an_api_replica_of_a_role_split_deployment_chat_is_not_declared_down(seeded_app_fresh, monkeypatch):
    """Role split: this process never starts the chat manager — the gateway
    replica does, and the proxy routes chat there. An absent local manager is
    the normal state, so the page must not announce an outage."""
    from app import roles
    from app.chat.config import ChatConfig

    monkeypatch.setattr(roles, "role_enabled", lambda role: role != roles.Role.GATEWAY)
    client = seeded_app_fresh["client"]
    client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    client.app.state.chat_manager = None
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["admin_token"]))
    assert resp.status_code == 200
    assert 'aria-label="Chat access"' not in resp.text


def test_a_role_split_replica_cannot_see_a_remote_gateway_outage(seeded_app_fresh, monkeypatch):
    """The known limit of the test above, pinned so it is a decision and not a
    surprise.

    `role_enabled` describes THIS process only. On a replica that does not
    hold the gateway role there is no signal about the gateway's health — an
    API-only deployment with no gateway anywhere, and one whose gateway failed
    chat startup, are indistinguishable from a healthy role split. The page
    stays optimistic in all three, and a chat attempt then answers 503
    `chat_disabled`.

    The alternative — treating "not the gateway" as unknown and warning — puts
    a false outage notice on every healthy role-split deployment, which is the
    common case. Closing this properly needs a cross-process readiness signal
    (a gateway heartbeat, or a health probe), which is infrastructure this
    page cannot invent on its own.
    """
    from app import roles
    from app.chat.config import ChatConfig

    monkeypatch.setattr(roles, "role_enabled", lambda role: role != roles.Role.GATEWAY)
    client = seeded_app_fresh["client"]
    # The shape Devin named: chat configured, no manager anywhere, and this
    # replica has no way to know it.
    client.app.state.chat_config = ChatConfig(enabled=True, provider="kai-agent")
    client.app.state.chat_manager = None
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["admin_token"]))
    assert resp.status_code == 200
    assert 'aria-label="Chat access"' not in resp.text, (
        "changing this is a product decision about role-split deployments, not a bug fix — see the docstring"
    )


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


def test_card_call_button_is_icon_only_and_footer_cannot_overflow(seeded_app_fresh):
    client = seeded_app_fresh["client"]
    resp = client.get("/agents", headers=_auth(seeded_app_fresh["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert "var label = esc('Call ' + agentName(a));" in resp.text
    assert "aria-label=\"' + label + '\"" in resp.text
    assert "FACT_ICONS.phone" in resp.text
    assert ".ag-card-acts { display: flex; align-items: center; gap: 6px; min-width: 0; }" in resp.text
