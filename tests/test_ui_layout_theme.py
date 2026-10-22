"""Chrome-layout switch (topnav/rail) + paper theme contract.

Three guarantees:

1. **Default-chrome regression guard** — with no theme/layout config,
   pages render the horizontal ``_app_header.html`` chrome and the
   ``blue`` palette exactly as before the paper redesign. Existing
   instances must see zero change without opting in.
2. **Opt-in rail layout** — ``AGNES_UI_LAYOUT=rail`` swaps the chrome
   for ``_app_rail.html`` (and only then).
3. **Paper theme registration** — ``AGNES_INSTANCE_THEME=paper`` stamps
   ``data-theme="paper"`` and the token sheet actually defines the
   palette block, so the value can't silently no-op.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.instance_config import get_instance_theme, get_ui_layout


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()

    app = shared_app
    yield TestClient(app)
    close_system_db()


@pytest.fixture
def admin_cookie(web_client):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from tests.helpers.auth import grant_admin

    password = "AdminPass1!"
    conn = get_system_db()
    UserRepository(conn).create(
        id="admin1",
        email="admin@test.com",
        name="Admin",
        password_hash=PasswordHasher().hash(password),
    )
    grant_admin(conn, "admin1")
    conn.close()
    resp = web_client.post("/auth/token", json={"email": "admin@test.com", "password": password})
    assert resp.status_code == 200, f"Bootstrap failed: {resp.text}"
    return {"access_token": resp.json()["access_token"]}


class TestResolvers:
    @pytest.fixture(autouse=True)
    def _reset_ui_layout_warn_once(self):
        """`get_ui_layout()`'s retired-value warning is gated by a
        module-global, once-per-process guard (`_warned_once_keys`) — reset
        it before every test in this class so one test setting a retired
        value (e.g. `test_ui_layout_topnav_value_is_inert`) can't silently
        suppress the warning another test asserts on."""
        import app.instance_config as ic

        ic._warned_once_keys = set()
        yield

    def test_ui_layout_defaults_to_rail(self, monkeypatch):
        monkeypatch.delenv("AGNES_UI_LAYOUT", raising=False)
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
        assert get_ui_layout() == "rail"

    def test_configured_rail_value_still_resolves_to_rail(self, monkeypatch):
        """Explicitly configuring the current value is a harmless no-op —
        the symmetric case to `test_ui_layout_topnav_value_is_inert` below
        (the OLD value is also inert): ANY configured value, current or
        retired, resolves to "rail"."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        assert get_ui_layout() == "rail"

    def test_ui_layout_typo_falls_back(self, monkeypatch):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "sidebar")
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
        assert get_ui_layout() == "rail"

    def test_ui_layout_topnav_value_is_inert(self, monkeypatch):
        """`topnav` used to be a valid value; the chrome switch is retired
        (Wave 0, 2026-08), so it no longer has any effect — rail is
        unconditional regardless of what's configured."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "topnav")
        assert get_ui_layout() == "rail"

    def test_ui_layout_retired_value_warns_once(self, monkeypatch, caplog):
        """A configured (retired) `instance.ui_layout`/`AGNES_UI_LAYOUT` value
        logs a single warning per process, not once per resolver call — the
        resolver runs on every page render, so a per-call warning would flood
        the log for the lifetime of a misconfigured instance."""
        import logging

        monkeypatch.setenv("AGNES_UI_LAYOUT", "topnav")
        with caplog.at_level(logging.WARNING, logger="app.instance_config"):
            assert get_ui_layout() == "rail"
            assert get_ui_layout() == "rail"
        assert caplog.text.count("is retired") == 1

    def test_theme_defaults_to_paper(self, monkeypatch):
        monkeypatch.delenv("AGNES_INSTANCE_THEME", raising=False)
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
        assert get_instance_theme() == "paper"

    def test_theme_accepts_paper(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
        assert get_instance_theme() == "paper"

    def test_theme_typo_falls_back_to_paper(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "papier")
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
        assert get_instance_theme() == "paper"

    def test_explicit_blue_theme_still_wins(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "blue")
        assert get_instance_theme() == "blue"

    def test_classic_experience_falls_back_to_redesign(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_EXPERIENCE", "classic")
        from app.instance_config import get_experience

        assert get_experience() == "redesign"


class TestRailBodyClearance:
    """The 240px body padding must be tied to the rail actually rendering.

    `data-ui-layout="rail"` is stamped on <html> from instance config, but the
    rail nav renders only for a signed-in user — so an unconditional padding
    survived onto pre-auth pages that have no rail, and `/login/password`
    centred its card inside a box shifted 240px right of the viewport (#1170).
    """

    def test_body_clearance_is_conditional_on_the_rail(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        assert 'html[data-ui-layout="rail"] body {' not in css, (
            "unconditional body padding is back — it applies on pre-auth pages that render no rail (#1170)"
        )
        assert 'html[data-ui-layout="rail"] body:has(.rail) {' in css

    def test_narrow_override_matches_the_desktop_selector(self, web_client):
        """`:has()` takes its argument's specificity, so the ≤1024px override
        must carry `:has(.rail)` too. A plain `body` there would lose to the
        desktop rule and keep reserving 240px in the top-bar layout — where the
        rail is a static block and the reservation is pure dead margin."""
        css = web_client.get("/static/css/rail.css").text
        narrow = css[css.index("@media (max-width: 1024px)") :]
        assert 'html[data-ui-layout="rail"] body:has(.rail) {\n        padding-left: 0;' in narrow, (
            "the narrow-screen override no longer matches the desktop rule's specificity"
        )

    def test_clearance_is_published_beside_every_padding_that_encodes_it(self, web_client):
        """`position: fixed` chrome cannot inherit the body padding — it is laid
        out against the viewport — so it reads the same edge from
        `--rail-clearance`. Every rule that sets the padding must set the
        variable to the SAME value in the same block, or the two drift and the
        fixed chrome ends up somewhere the content is not."""
        css = web_client.get("/static/css/rail.css").text
        # Only the blocks that actually declare the padding — a `body:has(.rail)`
        # rule carrying just the transition has no edge of its own to publish.
        blocks = [body for body in re.findall(r"body:has\(\.rail[^)]*\)\s*\{([^}]*)\}", css) if "padding-left:" in body]
        assert len(blocks) >= 3, blocks
        for body in blocks:
            pad = re.search(r"padding-left:\s*([^;]+);", body)
            var = re.search(r"--rail-clearance:\s*([^;]+);", body)
            assert pad and var, f"a rail clearance rule is missing one of the pair: {body!r}"
            # 0 and 0px are the same edge; compare numerically.
            assert float(pad.group(1).rstrip("px")) == float(var.group(1).rstrip("px")), body

    def test_no_fixed_chrome_hardcodes_the_expanded_rail_width(self):
        """The bug this guards: `.fbar-dock`, `.fbar-dock__veil` and `.ch-bulk`
        each pinned `left: 240px` under `html[data-ui-layout="rail"]`. 240px is
        the EXPANDED rail's width and nothing more, so once the rail could be
        collapsed to 56px the docked toolbar centred 184px right of its content
        and the veil's blur started 184px in — sliced off down its left edge.
        They read `--rail-clearance` now; a new literal is the same bug.

        rail.css is exempt because it OWNS the number — it is the one file that
        may say 240px, and the test above is what keeps the variable it
        publishes in step with the padding it declares."""
        offenders = []
        for path in sorted(Path("app/web/static/css").glob("*.css")):
            if path.name == "rail.css":
                continue
            # Declarations only — a comment recounting the old bug is not one.
            # Blanked in place (newlines kept) so line numbers stay reportable.
            code = re.sub(
                r"/\*.*?\*/",
                lambda m: "\n" * m.group(0).count("\n"),
                path.read_text(encoding="utf-8"),
                flags=re.DOTALL,
            )
            for lineno, line in enumerate(code.splitlines(), 1):
                if re.search(r"(?<![-\w])(left|right)\s*:\s*240px", line):
                    offenders.append(f"{path}:{lineno}: {line.strip()}")
        assert not offenders, "hardcoded rail offset — use var(--rail-clearance, 0px):\n" + "\n".join(offenders)


class TestRailOptIn:
    def test_rail_catalog_folds_into_the_library(self, web_client, admin_cookie, monkeypatch):
        """/catalog is no longer a browse surface.

        It rendered kind tabs (Data · Plugins · Memory · Recipes) over one
        grid of rows the Library already lists in full, off the same
        `StackResolver.browse()` — two destinations for one list. It now 302s
        into the Library with the Scope segment set to `available`, which is
        the question its tabs were really asking. Every detail route beneath
        it is untouched; this folded the shell only.
        """
        resp = web_client.get("/catalog", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/library?scope=available"

    def test_artefacts_redirects_to_library(self, web_client, admin_cookie, monkeypatch):
        """/artefacts was renamed to /library and redirects there, so old links,
        bookmarks and the onboarding tour keep working."""
        resp = web_client.get("/artefacts", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 307
        assert resp.headers["location"] == "/library"

    def test_agents_page_opens_builder_from_query(self, web_client, admin_cookie, monkeypatch):
        """The builder is an in-page view, so the Library reaches it through
        query params: `?new=1` (the "Build an agent" CTA) lands straight in the
        builder on a fresh agent, and `?open=<id>` (the Library's agent cards)
        opens that agent. Without this the page always rendered the LIST and
        both deep links silently dead-ended one click short of the builder."""
        resp = web_client.get("/agents/build", cookies=admin_cookie)
        assert resp.status_code == 200
        text = resp.text
        assert "routeFromQuery" in text
        assert "params.get('open')" in text
        assert "params.get('new')" in text
        # Boot routes through the query BEFORE falling back to the list.
        assert "if (!routeFromQuery()) renderList();" in text
        # One-shot — the param is stripped so a reload can't mint a second agent.
        assert "params.delete('new')" in text
        # `?new=1` shares the create path with the "+ New agent" button rather
        # than rendering an unsaved shell (the server owns the id).
        assert "createAgent(null)" in text

    def test_agent_builder_has_delete_action(self, web_client, admin_cookie, monkeypatch):
        resp = web_client.get("/agents/build", cookies=admin_cookie)
        assert resp.status_code == 200
        text = resp.text
        fn = re.search(r"function headActionsHtml\(a\) \{(.*?)\n  \}", text, re.DOTALL)
        assert fn, "headActionsHtml not found"
        existing = fn.group(1).rsplit("return headerStatusPill(a) +", 1)[-1]
        assert existing.index("data-ag-build-menu") < existing.index("data-ag-save")
        menu = re.search(r"function builderMenuActions\(a\) \{(.*?)\n  \}", text, re.DOTALL)
        assert menu, "builderMenuActions not found"
        assert "deleteAgent(a.id, { confirm: true })" in menu.group(1)
        assert "ownership.kind !== 'default'" in menu.group(1)
        assert "window.confirm(" in text
        assert "if (isNewAgent) {" in text
        assert "baseline = null; isNewAgent = false;" in text

    def test_agents_page_requires_auth(self, web_client, monkeypatch):
        resp = web_client.get("/agents", follow_redirects=False)
        assert resp.status_code in (302, 303, 307, 401, 403)


class TestRailChatHistory:
    """Rail chat-history migration (#896): the conversation history lives in the
    left rail, directly under New chat and present on every page (not just
    /chat). It is TWO collapsible sections — Pinned, then Chats — with no
    truncation and no "View all chats" control. The standalone "+ New chat"
    button is retired and the chat entry is renamed "New chat" (id="new-chat", so
    chat.js resets in place on /chat). All gated on can_chat. Topnav is
    unaffected — its in-page chat sidebar is unchanged."""

    def _enable_chat(self, web_client, monkeypatch):
        """Make can_chat true: chat enabled AND an explicit CHAT grant (admin
        god-mode does NOT short-circuit has_explicit_grant, so patch it)."""
        from app.auth import access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        # The bottom slot holds ONE occupant. An admin whose instance still has
        # setup pending gets the SETUP prompt, not the analyst checklist (see
        # `_setup_pending` in _app_rail.html) — and a bare test instance has
        # every step pending, which is how this used to render the analyst card
        # by accident. These tests are about that card's own anatomy, so they
        # render a settled instance where it is the occupant. The rule that
        # picks between the two has its own tests.
        import app.web.router as _router

        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)

    def test_onboarding_row_styling_contract(self, web_client, admin_cookie, monkeypatch):
        """Same `.rail-i` treatment as every other row (hover wash, no
        standing tint) — the progress ring carries the DS's brand accent for
        its filled arc, and the row retires itself at 5/5."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        css = web_client.get("/static/css/rail.css").text
        # No card chrome left on the button — it relies on `.rail-i` (added
        # directly in the markup) for its background/padding/hover treatment.
        assert 'html[data-ui-layout="rail"] .rail-getstarted-btn {' not in css, "the row has chrome of its own again"
        assert "rail-getstarted-ring" not in css
        # The count pill shares the setup row's (slightly stronger) ink.
        assert '.rail-setup .rail-i-count,\nhtml[data-ui-layout="rail"] .rail-getstarted-btn .rail-i-count {' in css
        # ...and it retires itself at 5/5 — nothing left to continue.
        assert ".rail-getstarted.is-complete {" in css
        assert "display: none" in css.split(".rail-getstarted.is-complete {", 1)[1].split("}", 1)[0]

    def test_onboarding_row_progress_is_js_driven_and_its_title_is_fixed(self, web_client, admin_cookie, monkeypatch):
        """The COUNT is written by the script; the TITLE no longer moves.

        It used to flip "Set up {brand}" → "Continue setup" on the first step,
        reading the brand seam (`brandShort()`, fed by `data-brand-short`) so an
        operator's brand survived the rewrite. Both halves of that are retired
        because the title is now the constant "Getting started" — which is what
        keeps it distinguishable from the chat hero's INSTANCE card, "Set up
        {brand}", when an admin sees both at once.

        A fixed title also removes the brand-seam hazard this test was half
        about: there is no brand in the string to replace with a literal.
        """
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        js = web_client.get("/static/js/chat_onboarding.js").text
        body = js.split("function updateGetStartedIndicator(", 1)[1].split("\n}", 1)[0]
        # Comments explain the retired flip by name, so only code is under test —
        # the same stripping tests/test_brand_prose_sweep.py does.
        code = "\n".join(ln for ln in body.splitlines() if not ln.strip().startswith("//"))
        assert 'const titleText = "Getting started";' in code
        assert "${done} of ${total} steps complete" in body
        # The retired flip, in either direction.
        assert '"Continue setup"' not in code
        assert "`Set up ${brandShort()}`" not in code


    def test_the_zone_labels_pinned_and_recent(self, web_client, admin_cookie, monkeypatch):
        css = web_client.get("/static/css/rail.css").text
        assert 'html[data-ui-layout="rail"] .rail-chatsec-hd {' in css
        for gone in (
            'html[data-ui-layout="rail"] .rail-chatsec-caret {',
            "rail-chatsec-hd-wrap",
            "rail-chatsec-count",
        ):
            assert gone not in css, gone
        link = css.split('html[data-ui-layout="rail"] .rail-history-all {', 1)[1].split("}", 1)[0]
        assert "color: var(--ds-text-muted)" in link
        hover = css.split('html[data-ui-layout="rail"] .rail-history-all:hover {', 1)[1].split("}", 1)[0]
        assert "background: var(--rail-hover-bg)" in hover

    def test_any_date_boundary_stays_quieter_than_a_conversation(self, web_client, admin_cookie, monkeypatch):
        """A date boundary ("Older") is the only label this zone can still grow,
        now that the section headers are gone. It must not arrive wearing the
        uppercase-700 voice they used: one list with a single loud label in the
        middle of it reads as two lists, which is the seam this zone just removed.

        Conditional on the rail styling date headers at all: whether a capped
        feed is short enough to need no date labels is a separate call, and this
        guard is about the hierarchy that applies whenever they DO render."""
        css = web_client.get("/static/css/rail.css").text
        selector = 'html[data-ui-layout="rail"] .rail-history .cloud-chat-list-group-header {'
        if selector not in css:
            return  # the rail renders no date headers — nothing to keep in line
        block = css.split(selector, 1)[1].split("}", 1)[0]
        assert "text-transform: none" in block
        assert "letter-spacing: 0" in block
        assert "font-weight: 600" in block

    def test_paused_admin_row_is_quiet_and_view_as_keeps_the_rail_clear(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        muted = css.split('html[data-ui-layout="rail"] .rail-i--muted {', 1)[1].split("}", 1)[0]
        assert "color: var(--ds-text-muted)" in muted
        assert 'html[data-ui-layout="rail"] .rail-i--muted .rail-i-label {\n    font-style: italic;' in css
        assert 'html[data-ui-layout="rail"] body:has(.view-as-banner) .rail {\n    top: 45px;' in css
        view_as = web_client.get("/static/css/view_as.css").text
        assert "body:has(.view-as-banner) {\n  padding-top: 45px;" in view_as, (
            "the page and the rail clear the same banner height"
        )
        narrow = css[css.index("@media (max-width: 1024px)") :]
        assert ".rail:not(.is-nav-open) {\n        position: sticky;\n        top: 0;" in narrow, (
            "the phone bar stays reachable while the page scrolls"
        )

    def test_view_all_and_the_chevron_reveal_on_hover_only_with_a_mouse(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        hover = css.split("@media (hover: hover) and (pointer: fine) {", 1)[1].split("\n}\n", 1)[0]
        assert ".rail-history-all:not([aria-current])" in hover and "opacity: 0;" in hover
        assert ".rail-chatsec-hd:has(:focus-visible) .rail-history-all" in hover, "keyboard focus reveals it too"
        assert ".rail-chatsec:hover .rail-chatsec-chev" in hover, "pointing anywhere at the list shows it can fold"
        assert ".rail-chatsec:hover .rail-history-all" in hover, "and where the rest of the chats are"
        narrow = css[css.index("@media (max-width: 1024px)") :]
        assert ".rail.is-nav-open :is(.rail-chatsec-toggle, .rail-history-all) {\n        min-height: 36px;" in narrow

    def test_sections_keep_one_owner(self, web_client, admin_cookie, monkeypatch):
        """There is ONE owner for the section chrome — rail_history.js, loaded on
        every rail page INCLUDING /chat (where chat.js owns only the rows, and
        calls in through window.railChatSections) — and exactly one thing left for
        it to decide: which of the two sections renders, from how many rows each
        holds.

        The disclosure is gone, so the per-section open flag it persisted is gone
        with it. Nothing about this region belongs in localStorage any more, and a
        `is-collapsed` class or an `aria-expanded` on a heading would be state
        with no control to set it."""
        js = web_client.get("/static/js/rail_history.js").text
        assert "window.railChatSections" in js, "chat.js needs a seam to re-sync after a render"
        chat_js = web_client.get("/static/js/chat.js").text
        assert "window.railChatSections" in chat_js, "/chat must re-sync the sections it re-renders"
        assert "pinned-chat-list" in js
        sync = js.split("function railSectionsSync() {", 1)[1].split("\n  }\n", 1)[0]
        assert 'rowsIn("pinned-chat-list") > 0) empty.hidden = true' in sync, (
            "an all-pinned list must not also say it is empty"
        )
        assert "agnes.rail.chatsec." not in js, "only the one Chats section has a saved state"
        for gone in ("isSecOpen", "rail-pinned-toggle"):
            assert gone not in js, gone

    def test_the_sidebar_shows_twenty_chats_pins_first(self, web_client):
        js = web_client.get("/static/js/rail_history.js").text
        assert "const RAIL_RECENT_LIMIT = 20;" in js
        cap = js.split("function capChats() {", 1)[1].split("\n  }\n", 1)[0]
        assert cap.index('"pinned-chat-list"') < cap.index('"chat-list"'), "pins spend the budget first"
        assert "RAIL_RECENT_LIMIT" in cap
        for gone in ("more pinned", "syncPinFade", "keepActivePinInView"):
            assert gone not in js, "one list: no separate pin scroll, fade or link"
        chat_js = web_client.get("/static/js/chat.js").text
        assert "const RAIL_RECENT_LIMIT = 20;" in chat_js, "keep the two renderers in step"
        css = web_client.get("/static/css/rail.css").text
        assert ".cloud-chat-list li[data-id].is-over-limit {\n    display: none;" in css
        assert 'html[data-ui-layout="rail"] .rail-history #pinned-chat-list {' not in css

    def test_the_row_menu_takes_the_pins_place_on_hover(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        hover = css.split("@media (hover: hover) {", 1)[1].split("\n}\n", 1)[0]
        assert "li[data-id]:is(:hover, :focus-within) :is(.cloud-chat-pin-flag" in hover
        assert "display: none;" in hover, "the pin and the row menu share the trailing slot, never at once"
        touch = css.split("@media (hover: none) {", 1)[1].split("\n}\n", 1)[0]
        assert ".cloud-chat-list li[data-id] {\n        padding-right: 32px;" in touch, (
            "on touch the always-on menu gets its own room"
        )


class TestRailTwoZones:
    """Rail IA: two fixed zones with the conversation list between them.

    Top zone   — New chat, then the Pinned + Chats sections.
    (scroll)   — the rest of both lists, inside .rail-history-body.
    Bottom     — Library · Agents, then Admin, then the
                 onboarding card, then the profile pinned to the very bottom.

    The order is the whole point of the layout, so it is asserted as one
    top-to-bottom sequence rather than per-item.
    """

    def _enable_chat(self, web_client, monkeypatch):
        from app.auth import access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        # The bottom slot holds ONE occupant. An admin whose instance still has
        # setup pending gets the SETUP prompt, not the analyst checklist (see
        # `_setup_pending` in _app_rail.html) — and a bare test instance has
        # every step pending, which is how this used to render the analyst card
        # by accident. These tests are about that card's own anatomy, so they
        # render a settled instance where it is the occupant. The rule that
        # picks between the two has its own tests.
        import app.web.router as _router

        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)


    def test_only_the_account_row_is_divided(self, web_client, admin_cookie, monkeypatch):
        css = web_client.get("/static/css/rail.css").text

        def block_for(selector):
            return css.split(selector, 1)[1].split("}", 1)[0]

        assert "border-top" in block_for('html[data-ui-layout="rail"] .rail-account {')
        assert "border-top" not in block_for('html[data-ui-layout="rail"] .rail-admin {'), (
            "Admin sits in the list without a rule above it"
        )
        assert "border-top" not in block_for('html[data-ui-layout="rail"] .rail-user-menu {')
        assert "border-top" not in block_for('html[data-ui-layout="rail"] .rail-history {')
        assert 'html[data-ui-layout="rail"] .rail-nav-browse {' not in css

    def test_accent_marks_where_you_are_and_nothing_else(self, web_client, admin_cookie, monkeypatch):
        """The rail's colour rule: the accent tint marks the ACTIVE row, hover is
        a neutral wash, and nothing carries a resting tint of its own.

        The rail has held every arrangement of this, so what the guard protects
        is the invariant rather than the values: exactly ONE thing in the column
        may own the accent. It broke when New chat took a standing tint while
        active rows were tinted too (one hue, four meanings), and again when
        hover took the accent while New chat still had it (a hovered row looked
        selected). Active wins the accent because it is persistent wayfinding;
        hover only has to be perceptible, since the pointer is already there."""
        css = web_client.get("/static/css/rail.css").text

        def block_for(selector):
            return css.split(selector, 1)[1].split("}", 1)[0]

        # One shared token per state, so the three rules of each cannot drift.
        assert "--rail-active-bg:" in css
        assert "--rail-hover-bg:" in css
        for selector in (
            'html[data-ui-layout="rail"] .rail-i.on {',
            'html[data-ui-layout="rail"] .rail-history .cloud-chat-list li.active,',
        ):
            assert "background: var(--rail-active-bg)" in block_for(selector), selector
        for selector in (
            'html[data-ui-layout="rail"] .rail-i:hover {',
            'html[data-ui-layout="rail"] .rail-history .cloud-chat-list li[data-id]:hover {',
        ):
            assert "background: var(--rail-hover-bg)" in block_for(selector), selector

        tokens = web_client.get("/static/css/design-tokens.css").text

        def resolve(value):
            for name in ("--ds-state-selected-bg", "--ds-state-hover"):
                if f"var({name})" in value:
                    return tokens.split(f"{name}:", 1)[1].split(";", 1)[0]
            return value

        active_token = resolve(css.split("--rail-active-bg:", 1)[1].split(";", 1)[0])
        hover_token = resolve(css.split("--rail-hover-bg:", 1)[1].split(";", 1)[0])
        assert "--ds-primary" in active_token, "the active row must own the accent"
        assert "--ds-primary" not in hover_token, "hover must not spend the accent a second time"
        # If both states ever go neutral again, the stronger must be an ink-mix:
        # the surface ramp is not monotonic across themes (in dark, `sunken`
        # lands darker than `dim`), so the two would swap places.
        assert "--ds-surface-sunken" not in active_token

    def test_rows_share_one_height(self, web_client, admin_cookie, monkeypatch):
        """Every row in the column sizes off `--rail-row-h`.

        The account block is the one exception and it is still DERIVED
        (`calc(var(--rail-row-h) + …)`), not a free number: it carries two lines
        and a 32px avatar, so it cannot be a 38px row — but a hardcoded height
        there is how a column's rhythm stops being one system and becomes a pile
        of values that happen to look close. The guard is the derivation, not the
        single value."""
        css = web_client.get("/static/css/rail.css").text
        assert "--rail-row-h:" in css
        for selector in (
            'html[data-ui-layout="rail"] .rail-i {',
            'html[data-ui-layout="rail"] .rail-history .cloud-chat-list li[data-id] {',
        ):
            body = css.split(selector, 1)[1].split("}", 1)[0]
            assert "min-height: var(--rail-row-h)" in body, selector

        user = css.split('html[data-ui-layout="rail"] .rail-user {', 1)[1].split("}", 1)[0]
        assert "min-height: calc(var(--rail-row-h)" in user, (
            "the account block must derive its height from the row ladder, not pick one"
        )

    def test_recents_are_capped_by_a_destination_not_by_an_expander(self, web_client, admin_cookie, monkeypatch):
        """The region still fills the free space between the two zones and scrolls
        inside its own box, in ONE state — so the bottom zone never moves.

        What changed with /chats: the recent feed is capped again. The cap that
        was removed had nowhere to go (five rows on a screen with room for nine,
        plus a "Show more" whose only job was to undo a limit we imposed
        ourselves); this one hands the long tail to a page built for it. So the
        contract is: a cap, and a DESTINATION — never a second state of this
        list. The two-state machinery stays retired in CSS and in JS.

        The destination is `.rail-history-all`, a link at the foot of the region,
        with the Chats row in the nav zone as its COLLAPSED form — the link is
        inside the part of the rail that collapse hides, so the icon row stands in
        there and neither is ever conditional on having used it."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        css = web_client.get("/static/css/rail.css").text
        body = css.split('html[data-ui-layout="rail"] .rail-history-body {', 1)[1].split("}", 1)[0]
        assert "flex: 1 1 0" in body
        assert "overflow-y: auto" in body
        # min-height:0 (and no floor) so a short viewport shrinks the list rather
        # than pushing the bottom zone past the fold — `.rail` cannot scroll.
        assert "min-height: 0" in body
        # No collapsed/expanded pair, and no in-place expander.
        assert ".rail-history.is-expanded" not in css
        assert "rail-history-more" not in css
        js = web_client.get("/static/js/rail_history.js").text
        assert "recentsExpanded" not in js
        # The constructor CALL, not the bare word: the comment that records why
        # the observer was removed names it, and asserting on the name alone
        # would forbid explaining the removal.
        assert "new MutationObserver" not in js
        assert "applyTruncation()" not in js
        # The cap itself, and its destination.
        assert "slice(0, RAIL_RECENT_LIMIT)" in js
        # The destination is the foot-of-the-list link, and it is STATIC markup:
        # the renderer has no say in whether it shows, which is what made the
        # first version of it unreachable on a first run.
        assert 'html[data-ui-layout="rail"] .rail-history-all {' in css
        assert "rail-history-all" not in js, "the link must not be conditional on a render"


class TestRailHelpMenuAndAccountMenu:
    """The sidebar's bottom zone: one `?` for support and orientation, one
    account menu for who you are signed in as, and nothing crossing over.

    What this replaced is the reason the guards are this specific. Support and
    product help were in three places at once — "Report a problem" as a rail
    foot row AND an account-menu item onto the same dialog, "My reports" as an
    account-menu item with no rail entry, "How Agnes works" / "Start over
    onboarding" / "Show setup checklist" filed beside Profile and Change
    password. Nothing had an obvious home, so the account menu became the shelf
    for whatever fitted nowhere, eleven items deep across four unrelated jobs.
    """

    def _enable_chat(self, web_client, monkeypatch):
        import app.auth.access as access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        # The bottom slot holds ONE occupant. An admin whose instance still has
        # setup pending gets the SETUP prompt, not the analyst checklist (see
        # `_setup_pending` in _app_rail.html) — and a bare test instance has
        # every step pending, which is how this used to render the analyst card
        # by accident. These tests are about that card's own anatomy, so they
        # render a settled instance where it is the occupant. The rule that
        # picks between the two has its own tests.
        import app.web.router as _router

        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)


    def _help_panel(self, rail):
        """The `?` panel and NOTHING after it.

        Bounded on the right for a reason: `rail.split('id="railHelpPanel"')[1]`
        reads as "inside the panel" and means "anywhere at or after it", which
        includes the entire account menu. Every assertion about an item living
        in the `?` would have passed just as well with that item back in the
        account menu — i.e. the exact regression these guards exist to catch."""
        assert 'id="railHelpPanel"' in rail
        return rail.split('id="railHelpPanel"', 1)[1].split('id="userMenu"', 1)[0]

    def _account_panel(self, rail):
        assert 'id="userMenuPanel"' in rail
        return rail.split('id="userMenuPanel"', 1)[1].split('id="railHelpMenu"', 1)[0]



    def test_the_account_zone_has_one_divider_above_the_pair(self, web_client):
        css = web_client.get("/static/css/rail.css").text

        def block_for(selector):
            return css.split(selector, 1)[1].split("}", 1)[0]

        assert "border-top" in block_for('html[data-ui-layout="rail"] .rail-account {')
        assert "border-top" not in block_for('html[data-ui-layout="rail"] .rail-help {')
        assert "border-top" not in block_for('html[data-ui-layout="rail"] .rail-user-menu {')


    def test_nothing_behind_an_open_menu_may_open_itself(self, web_client):
        """A real overlap, not a precaution.

        The Help panel is painted over the onboarding card one row above it, and
        that card reveals on CSS `:hover` — which does not care what is on top.
        Moving the pointer INTO the open menu put it over the card underneath,
        which opened its own popover at the same layer and painted it across the
        menu the caller was reading. Two cards over each other, from the other
        direction.

        js/rail_menu.js flags the rail while any surface is open; the flag turns
        that one reveal off for the duration."""
        css = web_client.get("/static/css/rail.css").text
        # The stronger form of the same guarantee: the onboarding steps have NO
        # hover reveal left to leak. They expand in flow now, and a disclosure
        # that pushes the layout must be asked for — opening it on hover would
        # re-lay the sidebar out every time a pointer crossed the row on its way
        # to the account block.
        assert ".rail-getstarted:hover .rail-getstarted-panel" not in css, (
            "an in-flow disclosure must not open on hover"
        )
        assert ".rail-getstarted:focus-within .rail-getstarted-panel" not in css
        assert 'html[data-ui-layout="rail"] .rail-getstarted.is-open .rail-getstarted-panel' in css

        # The flag stays, and so does its rule: it is what proves the overlap
        # cannot come back if anything in this column ever floats again.
        js = Path("app/web/static/js/rail_menu.js").read_text()
        assert 'classList.toggle("rail-menu-open"' in js
        # Shared by every surface, so it may only come off when the LAST one
        # closes — otherwise closing one menu lifts a suppression another needs.
        assert "anyOpen(surface)" in js

    def test_the_rail_has_one_stacking_scale(self, web_client):
        """It was five ad-hoc numbers whose gaps were not decisions but the
        order the features happened to be written in. Two layers is all this
        chrome has: a chip that annotates the column, and everything the caller
        opened — which are mutually exclusive by construction, so they share a
        value rather than racing for the top."""
        css = web_client.get("/static/css/rail.css").text
        assert "--rail-z-chip:" in css and "--rail-z-popover:" in css
        # Only what still FLOATS carries a stacking order. The onboarding steps
        # expand in flow now, so their panel has none at all — which is the
        # point: a layer you do not have cannot be in the wrong order.
        for panel in (
            'html[data-ui-layout="rail"] .rail-help-panel {',
            'html[data-ui-layout="rail"] .rail-user-menu .app-user-menu-panel {',
        ):
            body = css.split(panel, 1)[1].split("}", 1)[0]
            assert "z-index: var(--rail-z-popover)" in body, panel
        # The onboarding steps open BESIDE the column now, exactly as Help
        # does, so they are a popover again and carry the popover layer. The
        # rule this replaced required the opposite, from the build where the
        # panel expanded in flow. That was the wrong lesson from a real bug:
        # the original popover opened upward IN PLACE, over the column, which
        # covered the conversation list and put a card under the pointer on the
        # way to Help. Going in-flow fixed both and charged the column for it —
        # opening the checklist cut the conversation list from six rows to
        # four. Sideways fixes both and charges nothing, because the panel is
        # not in the column. What the scale still forbids is a THIRD value.
        body = css.split('html[data-ui-layout="rail"] .rail-getstarted-panel {', 1)[1].split("}", 1)[0]
        assert "z-index: var(--rail-z-popover)" in body
        assert "left: calc(100% + 6px)" in body, "it must open beside the rail, not over it"





    def test_the_account_menu_opens_above_its_row(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        wide = css.split("@media (min-width: 1025px) {", 1)[1].split("\n}\n", 1)[0]
        panel = wide.split(".rail:not(.rail-icon-mode):not(.rail-topbar) .rail-account .app-user-menu-panel {", 1)[
            1
        ].split("}", 1)[0]
        assert "bottom: calc(100% + 6px);" in panel and "left: 0;" in panel and "right: 0;" in panel


    def test_the_collapsed_rail_flies_the_help_menu_out_beside_the_strip(self, web_client):
        """A 232px menu anchored to a 40px row renders as a ribbon of clipped
        labels over the icon column. It opens beside the strip instead — on
        EVERY collapsed page, not only the strip-only ones, because this menu
        opens on a CLICK and a click does not peek the column open."""
        css = web_client.get("/static/css/rail.css").text
        collapsed = css.split('html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-help-panel {', 1)[1].split(
            "}", 1
        )[0]
        assert "left: calc(100% + 14px)" in collapsed
        assert "bottom: 0" in collapsed


    def test_an_open_flyout_needs_no_peek_gate(self, web_client):
        css = web_client.get("/static/css/rail.css").text
        js = Path("app/web/static/js/rail_menu.js").read_text()
        assert "rail-flyout-open" not in css
        assert "rail-flyout-open" not in js
        assert "rail-no-peek" not in css



    def test_arrow_keys_walk_menu_items_and_tab_walks_everything(self):
        """The account panel holds a control that is IN it without being an item
        OF it: the theme switcher, a radiogroup with its own arrow semantics.
        Sweeping every focusable into the arrow cycle walked those three radios
        as if they were menu items and preventDefault'd their native selection
        away. Restricting the TAB cycle the same way would have put the one
        non-menu-item control out of keyboard reach entirely — so the two lists
        are deliberately different."""
        js = Path("app/web/static/js/rail_menu.js").read_text()
        items = js.split("function itemsIn(panel) {", 1)[1].split("}", 1)[0]
        assert "'[role=\"menuitem\"]'" in items or '"[role="menuitem"]"' in items
        assert "input" not in items, "arrow navigation must not sweep in form controls"
        assert "function focusablesIn(panel) {" in js
        tab = js.split('if (e.key === "Tab") {', 1)[1].split("}", 1)[0]
        assert "focusablesIn(panel)" in tab, "the Tab trap must cycle every focusable, not only menu items"

    def test_a_modified_click_on_the_chats_row_is_left_alone(self):
        """Cmd/Ctrl/Shift-click on a link is the caller asking for a new tab.
        The flyout used to swallow it — `preventDefault()` ran for every
        left-click while the rail was collapsed — and a comment claimed the
        guard lived somewhere it did not."""
        js = Path("app/web/static/js/rail_menu.js").read_text()
        handler = js.split('trigger.addEventListener("click", function (e) {', 1)[1]
        # Split on the CALL, not the word: the comment above the guard names
        # `shouldIntercept` too, and splitting on the bare identifier cut the
        # block in half before the checks it was meant to find.
        guard = handler.split("opts.shouldIntercept()", 1)[0]
        for mod in ("metaKey", "ctrlKey", "shiftKey", "altKey"):
            assert mod in guard, f"{mod} must be checked BEFORE the click is intercepted"

    def test_the_shortcut_does_not_fire_from_under_a_modal(self):
        """`?` opening the help menu behind a focus-trapping dialog gives the
        caller a menu they can neither reach nor dismiss — including, pointedly,
        the dialog this menu's own "Report a problem" just opened."""
        js = Path("app/web/static/js/rail_menu.js").read_text()
        shortcut = js.split('if (e.key !== "?"', 1)[1].split("});", 1)[0]
        # Code only: the guard's own comment quotes the selector it replaced.
        shortcut = "\n".join(ln for ln in shortcut.splitlines() if not ln.strip().startswith("//"))
        assert "isTyping(document.activeElement)" in shortcut
        # "Open" is a STATE. #issue-dialog is a `<div role="dialog">` that sits
        # in the DOM closed, without `hidden`, shown off `.is-open` — so a guard
        # on `[role="dialog"]:not([hidden])` blocked the shortcut on every page
        # with issue reporting (Devin Review on #2523). The guard has to read
        # whether a dialog is actually rendered, native `<dialog open>` included.
        assert "modalOpen()" in shortcut
        guard = js.split("function modalOpen() {", 1)[1].split("\n  }\n", 1)[0]
        assert '[role="dialog"], dialog' in guard
        assert "dlg.open" in guard and "offsetWidth > 0" in guard
        assert ":not([hidden])" not in guard, "an attribute-only guard is the bug"

    def test_the_flyout_opens_on_the_conversations(self):
        js = Path("app/web/static/js/rail_menu.js").read_text()
        css = Path("app/web/static/css/rail.css").read_text()
        assert "data-chats-flyout-new" not in js
        assert "rail-history-new" not in css
        on_open = js.split("onOpen: function () {", 1)[1].split("},", 1)[0]
        assert ".cloud-chat-list-link" in on_open and "[data-chats-flyout-all]" in on_open


class TestRailBrandMark:
    """A custom lockup survives the 56px strip (#1898 item 5).

    The rail collapses to a glyph strip, and `.rail-logo` clips what does not
    fit. The built-in brand is two elements — an orb that fits plus a wordmark
    span the collapse hides — so it has always been fine. An instance with
    `instance.logo_svg` set had ONE element there, so the strip rendered a
    wordmark cropped mid-glyph: half a word, reading as a broken image.

    A lockup now gets a second half too: the operator's own monogram
    (`instance.logo_mark_svg`) or, failing that, the brand's initial."""

    LOCKUP = '<svg viewBox="0 0 100 30"><text y="22">EXAMPLECO</text></svg>'
    MARK = '<svg viewBox="0 0 28 28" id="operator-mark"><rect width="28" height="28"/></svg>'






    def test_the_strip_swaps_the_two_and_moves_nothing(self, web_client, admin_cookie):
        """CSS decides which half is on screen, and it must be the same mechanism
        the labels use: `visibility` (the box stays in flow) for the lockup, and
        an out-of-flow mark — so peeking the rail animates a cross-fade, never a
        relayout of the brand row."""
        css = web_client.get("/static/css/rail.css").text
        base = css.split('html[data-ui-layout="rail"] .rail-logo-mark {', 1)[1].split("}", 1)[0]
        assert "position: absolute" in base, "an in-flow mark would move the row on every peek"
        assert "visibility: hidden" in base, "expanded belongs to the lockup"
        # Collapsed: the lockup is hidden with the labels, the mark comes in.
        assert 'html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-logo-full,' in css
        strip = css.split('html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-logo-mark {', 1)[1].split("}", 1)[0]
        assert "visibility: visible" in strip

    def test_a_mark_given_as_an_img_is_sized_like_an_svg_one(self, web_client):
        """`logo_mark_svg` is pasted HTML, and operators paste an
        `<img src="data:image/svg+xml;base64,…">` as often as an inline
        `<svg>`. Sized only by an `svg` selector, an `<img width="76">` rendered
        at its own size in the 30px mark box and `.rail-logo`'s clip cut out
        its top-left corner — a shard of the badge, reading as a broken logo.
        The chat hero's `.cld-brand-mark` already sizes both; the rail must
        too, and the lockup likewise."""
        css = web_client.get("/static/css/rail.css").text
        mark = css.split('html[data-ui-layout="rail"] .rail-logo-mark img {', 1)[1].split("}", 1)[0]
        assert "width: 26px" in mark and "height: 26px" in mark
        assert "object-fit: contain" in mark
        lockup = css.split('html[data-ui-layout="rail"] .rail-logo img {', 1)[1].split("}", 1)[0]
        assert "height: 28px" in lockup and "width: auto" in lockup

    def test_the_swap_is_stepped_when_motion_is_reduced(self, web_client):
        """Both halves, in the rail's existing reduced-motion opt-out. Listing one
        direction only would leave that direction cross-fading against a width
        that jumps — which is the exact mismatch the opt-out exists to prevent."""
        css = web_client.get("/static/css/rail.css").text
        block = css.split("@media (min-width: 1025px) and (prefers-reduced-motion: reduce) {", 1)[1].split(
            "transition: none;", 1
        )[0]
        for half in ("rail-logo-full", "rail-logo-mark"):
            assert half in block, f"{half} must be listed"


class TestRailChatsDestination:
    """/chats is reachable at BOTH rail widths, and every rail row has an icon.

    These two facts are one contract. The rail collapses to a 56px glyph strip —
    by default on /admin — so a row with no icon is a row that DISAPPEARS when it
    collapses. That is exactly how the way to /chats went missing once: the whole
    conversation region is text (two section labels plus titles), its only door
    out was a "View all chats" link inside it, and that link was itself hidden
    until the caller had a conversation. On an admin page the product therefore
    had NO path to the chat list, and on a first run it had none anywhere.

    Both halves are answered, and by different things:

      • EXPANDED — the lists are on screen and "View all chats" closes them. It
        is static markup now, so a first run gets the link with an empty list.
      • COLLAPSED — the lists cannot render in a glyph strip, so `#nav-chats`
        stands in for the whole zone: a `.rail-i` with a speech bubble, folded
        away again (`.rail-i--collapsed-only`) the moment the rail opens, so the
        two are never on screen together.

    That holds on an ADMIN page too (#1898 item 6): the lists render there as
    well, so the row folds on peek exactly as it does anywhere else. While they
    did not, the row kept its place at every width — there was nothing for it to
    hand off to.

    The icon rule is asserted directly, because the next text-only row would
    reintroduce the same bug in a different place."""

    def _enable_chat(self, web_client, monkeypatch) -> None:
        """Same recipe as TestRailHistory's — chat enabled AND an explicit grant
        (admin god-mode does not short-circuit has_explicit_grant)."""
        from app.auth import access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        # The bottom slot holds ONE occupant. An admin whose instance still has
        # setup pending gets the SETUP prompt, not the analyst checklist (see
        # `_setup_pending` in _app_rail.html) — and a bare test instance has
        # every step pending, which is how this used to render the analyst card
        # by accident. These tests are about that card's own anatomy, so they
        # render a settled instance where it is the occupant. The rule that
        # picks between the two has its own tests.
        import app.web.router as _router

        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)







    def test_the_chain_is_wired_end_to_end_without_a_stub(self, web_client, admin_cookie, monkeypatch):
        """The two tests around this one inject the chain through the Jinja
        global, which proves the ROW renders and proves nothing about how the
        row gets its data.

        That gap is not hypothetical: it let a build pass every test while the
        row appeared on no page at all, and the twenty minutes that followed
        went on debugging a template that was fine. So this one calls the real
        registered global — resolver, memo and registration included — and
        only asserts the shape, because the numbers depend on the fixture's
        instance and pinning them would make this a test of the seed data.
        """
        import app.web.router as _router
        from tests._wait import wait_until

        chain = wait_until(_router.templates.env.globals["admin_setup_rail"], timeout=10)
        assert chain["total"] > 0
        assert isinstance(chain["steps"], list) and chain["steps"]
        for st in chain["steps"]:
            assert st["label"], "a step with no label renders as an empty row"
            assert st["href"], "every step is a door — one with no href is a dead line of text"


    def test_both_launcher_cards_share_one_popover_implementation(self):
        """The chain card must be openable and collapsible, like its twin.

        It reuses `.rail-getstarted` for its LOOK but carries its own ids so
        chat_onboarding.js cannot write analyst numbers into it — and those
        distinct ids also took it out of the only wiring that made the panel
        clickable, which lived inline in rail_history.js bound to
        `rail-getstarted-*`. The chain could be previewed on hover and never
        opened, pinned or collapsed: two cards that are the same object
        visually, behaving differently, the second one worse.

        Asserted structurally rather than by driving a browser: that the
        behaviour has ONE definition and both cards call it. A copy in the
        second file would pass any behavioural test and drift on the next fix.
        """
        js = Path(__file__).resolve().parents[1] / "app/web/static/js"
        helper = (js / "rail_popover.js").read_text()
        history = (js / "rail_history.js").read_text()
        chain = (js / "rail_setupchain.js").read_text()

        # The behaviour lives in the helper…
        for behaviour in ("is-open", "is-closed", "Escape", "mouseleave", "aria-expanded"):
            assert behaviour in helper, f"the shared popover lost its {behaviour} handling"

        # …and BOTH cards reach it through the same call.
        assert "railPopover.wire" in history, "the analyst card no longer uses the shared popover"
        assert "railPopover.wire" in chain, "the chain card is not wired for click/collapse"

        # No second copy: `.is-closed` is the tell — it is the one class only
        # this behaviour touches, so a file setting it is a file that
        # reimplemented the behaviour rather than calling it. Matched as a
        # string LITERAL, not as prose: both files discuss the class in
        # comments (rail_setupchain.js's explains why it stopped setting it by
        # hand), and a guard that cannot tell code from a comment about code
        # fires on the very note that documents the fix.
        for name, src in (("rail_history.js", history), ("rail_setupchain.js", chain)):
            assert '"is-closed"' not in src and "'is-closed'" not in src, (
                f"{name} manipulates `.is-closed` directly — that is the shared "
                "popover's business, and a second copy of it will drift"
            )

    def test_the_analyst_panel_advertises_the_collapse(self):
        """A chevron, last in the actions row, on the onboarding launcher's panel.

        The panel closed four ways before this — a second click on the
        launcher, click-away, Escape, mouse-leave — and advertised none of
        them, so the card read as something that opens and then stays. The
        chevron is the only visible affordance for putting it away.

        It goes LAST in the actions row, past the ↻ replay button: the chevron
        acts on the panel, ↻ acts on the panel's contents, so the outermost
        control sits furthest right. Asserted by index rather than by eye,
        because the two are adjacent in one template string and a later edit
        reorders them without looking wrong.

        Only the analyst panel is checked. The admin setup chain has no panel
        in the rail any more — it is the "Finish setup" row leading to /admin —
        so there is no second launcher to hold to the same rule.
        """
        js = Path(__file__).resolve().parents[1] / "app/web/static/js"
        onboarding = (js / "chat_onboarding.js").read_text()

        actions = onboarding.split("cloud-chat-journey-actions", 1)[1].split("</div>", 1)[0]
        assert "data-rail-popover-collapse" in actions
        assert actions.index("data-journey-replay") < actions.index("data-rail-popover-collapse"), (
            "the chevron must sit to the RIGHT of the refresh button"
        )

        # Rail only: the inline /chat panel is part of the page, not a popover
        # hanging off a launcher, so it keeps "×" (a different action) instead.
        assert "data-journey-close" in actions

    def test_the_collapse_chevron_is_delegated_not_bound(self):
        """chat_onboarding.js rebuilds the analyst panel's innerHTML on every
        journey update, so a handler attached to the chevron would be discarded
        with the button the first time a step completed — the control would work
        until the user did something, then quietly stop. The listener lives on
        the document instead.

        Asserted because the failure is invisible: a per-button handler passes
        every "does the chevron close the panel" check on a freshly loaded page.
        """
        js = Path(__file__).resolve().parents[1] / "app/web/static/js"
        popover = (js / "rail_popover.js").read_text()
        onboarding = (js / "chat_onboarding.js").read_text()

        assert 'document.addEventListener("click"' in popover
        assert "data-rail-popover-collapse" in popover
        # The renderer supplies the attribute and nothing else — no
        # addEventListener on the chevron it just built.
        rendered = onboarding.split("data-rail-popover-collapse", 1)[1].split("</div>", 1)[0]
        assert "addEventListener" not in rendered


        # (The Getting started row that takes the slot carries its OWN count —
        # steps left on the analyst checklist — which is a different number.)


class TestRailAdminIsOnePlainLink:
    """Admin in the rail is ONE plain link to /admin, on every page.

    It used to open a hover/focus flyout listing seven "areas", each with its
    own panel of links beside the column. That was a second, hand-written copy
    of the admin inventory in `app/web/admin_nav.py`, and it had already
    drifted from it: different labels, different grouping, and three
    `/documentation` links that are not admin pages at all (that route is
    gated by `get_current_user`, not `require_admin`). Two IAs for one section
    is a maintenance trap, and the flyout was the wrong half to keep — it could
    only ever be a menu, where `/admin` is a page that explains itself and
    carries those Documentation links on its own card grid.

    These tests are the replacement for four that pinned the flyout's
    anatomy (subitem rows, button-not-nested-details, positioned-not-inline,
    and the active/traced-area marking)."""

    def test_documentation_is_still_reachable_from_the_hub(self, web_client, admin_cookie, monkeypatch):
        """The flyout was the only rail path to the API Guide. Retiring it is
        only safe because /admin carries those links — assert that, rather
        than trusting it."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        resp = web_client.get("/admin", cookies=admin_cookie)
        assert resp.status_code == 200
        assert 'href="/documentation/api"' in resp.text


class TestDashboardLandingRedirect:
    """The Dashboard IS Chat's pre-conversation state (chat.html's rail empty
    state, see TestRailDashboard), so /dashboard 302s to /chat for
    chat-granted users; grant-less users get the 302 to the Library (not My
    Stack — /stack is retired, #1088; the page exists to start Agnes
    conversations, so without a grant it would be a dead shell)."""

    def test_rail_dashboard_redirects_to_chat_with_grant(self, web_client, admin_cookie, monkeypatch):
        from app.auth import access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        resp = web_client.get("/dashboard", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/chat"

    def test_rail_dashboard_redirects_to_library_without_chat_grant(self, web_client, admin_cookie, monkeypatch):
        """The grant-less landing is the Library, not My Stack: /stack is no
        longer a rail destination (#1088), so landing there would strand the
        caller on a page the rail neither links to nor highlights."""
        # Chat is disabled by default in tests, so can_chat is False.
        resp = web_client.get("/dashboard", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/library"

    def test_ask_is_retired(self, web_client, admin_cookie, monkeypatch):
        """The /ask hero is retired — it 302s to / rather than rendering."""
        resp = web_client.get("/ask", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/"


class TestRailDashboard:
    """The rail Dashboard = Chat's pre-conversation state: /chat with no
    active conversation renders the Agnes-centric dashboard (greeting, the
    REAL composer, activity panels, guided task starters) and hides it the
    moment a conversation starts. One composer, one conversation flow —
    there is no separate dashboard page or second chat input."""

    def _enable_chat(self, web_client, monkeypatch):
        """Make can_chat true — same recipe as TestRailChatHistory."""
        from app.auth import access

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)

    def test_dashboard_caption_block_is_not_a_scroller(self, web_client):
        """`#chat-capabilities` must not keep the base rule's `overflow-y: auto`
        under the rail.

        The base `.cloud-chat-capabilities` rule was written for the retired
        topnav empty state, where the panel held the capability cards inside a
        bounded (`flex: 0 1 auto`) column and legitimately scrolled. The rail
        dashboard reuses the same element for two lines at natural height —
        the trust caption and the "Ask … anything" heading — where the
        inherited value can only do harm: the block's height lands on a
        fraction, Chrome resolves that to ~0.5px of scrollable overflow, and
        `auto` paints a scrollbar for it. It rendered as a ~59px grey thumb
        floating inside the page (the panel is the 1280px --rdb-col, not the
        full width), appearing and disappearing with the viewport width as
        the heading's clamp() moved the fraction around.

        Sub-pixel overflow is invisible to `scrollHeight - clientHeight` (it
        rounds to 0), so nothing downstream would catch a regression here.
        """
        css = web_client.get("/static/css/chat.css").text

        def block(selector: str) -> str:
            start = css.index(selector + " {")
            return css[start : css.index("}", start)]

        rail = block('html[data-ui-layout="rail"] .cloud-chat-capabilities')
        assert "overflow: visible" in rail, (
            "the rail dashboard rule no longer cancels the base overflow — the "
            "sub-pixel scrollbar on the caption/heading block is back"
        )

    @staticmethod
    def _tables_registered(monkeypatch):
        """Report the instance as having registered tables.

        This class signs in with `admin_cookie` against a `tmp_path` instance,
        which has none — the state in which /chat shows the "no data is
        registered yet" notice. Tests about the ordinary landing page say so
        with this; the notice has its own tests below.

        TWO signals, because the page reads two: the setup journey's `tables`
        step, and the count of NON-INTERNAL registry rows. The second exists
        because the first counts Agnes's own `agnes_*` telemetry tables, which
        a fresh instance registers at boot — so the journey reports "tables
        done" on an instance with no company data at all, and the state was
        unreachable in production (see
        tests/test_web_chat_empty_state.py::TestWhatCountsAsAnEmptyInstance).
        """
        import app.web.router as web_router
        from app.services import admin_dashboard

        class _HasCompanyTables:
            def count_non_internal(self):
                return 3

            def list_all(self):
                return [{"id": "orders", "source_type": "keboola", "query_mode": "local"}]

        monkeypatch.setattr(web_router, "table_registry_repo", lambda: _HasCompanyTables())
        monkeypatch.setattr(
            admin_dashboard,
            "resolve_journey",
            lambda: {
                "setup": {
                    "steps": [{"key": "tables", "done": True, "failed": False, "cta": "x", "href": "/x"}],
                    "complete": False,
                    "done_count": 1,
                    "total": 6,
                    "summary": "",
                }
            },
        )

    @staticmethod
    def _dev_mode(monkeypatch):
        """Turn the local-dev preview gate on.

        Patches the FUNCTION rather than setting LOCAL_DEV_MODE=1: the env var
        also switches the whole auth layer to auto-login as a seeded dev user
        that does not exist in this fixture's DB, which would change who is
        making the request — the one thing these tests must hold still.
        """
        import app.auth.dependencies as deps

        monkeypatch.setattr(deps, "is_local_dev_mode", lambda: True)

    def test_admin_notice_states_the_instance_has_no_data(self, web_client, admin_cookie, monkeypatch):
        """One line, not a checklist.

        A six-step panel with a "0 of 6 done" meter lived in the hero slot and
        was removed as misleading: it read as onboarding, existed only before
        the first message, and disappeared for good at 6 of 6 — exactly when an
        admin might still want another source. What survives is the single
        claim that is a FACT rather than a milestone: with nothing registered, no
        answer can be GROUNDED in company data.

        Note the scope, because the copy got this wrong once. It read "it knows
        nothing about your company yet, so it can answer nothing" — and that
        second clause was false: this state's own placeholder ("Ask how to get
        Agnes set up…") and its two suggested questions all get real answers from
        general knowledge. A reader who typed one would catch the page lying on
        their first attempt. What is missing is the grounding, not the answering,
        so that is the line the copy draws.
        """
        self._enable_chat(web_client, monkeypatch)
        # NOT patched: the tmp_path instance genuinely has no registered table.
        text = web_client.get("/chat", cookies=admin_cookie, follow_redirects=False).text

        # The message is the page's own heading and lede now, not a bar above
        # them: a notice repeating the heading directly underneath said it twice.
        assert "Set up Agnes for your team" in text, "zero-state heading missing on an instance with no data"
        # The CONSEQUENCE, scoped to what is actually true: answers are ungrounded,
        # not absent.
        #
        # Read off the lede with whitespace collapsed — the sentence wraps across
        # source lines, so a raw substring search can fail on a phrase that is
        # plainly present on the page. (It did: "answer from your own numbers"
        # straddles a newline in the template.)
        lede = re.sub(r"\s+", " ", text.split('class="cld-lede">', 1)[1].split("</p>", 1)[0]).strip()
        assert "answers from general knowledge" in lede, "the consequence is what makes the fact mean something"
        assert "answer from your own numbers" in lede, "…and what changes when you connect a source"
        # The overclaim must not come back in either of its old forms.
        for lie in ("so it can answer nothing", "nobody can ask anything"):
            assert lie not in text, f"the page must not claim it cannot answer: {lie!r}"
        # "your company", never the org name — `instance.name` is routinely
        # product-shaped and turns the sentence into a bug.
        assert "your company's data" in text
        assert "AI Data Analyst answers" not in text
        # ONE action, and it closes the introduction rather than opening a card
        # above the composer. The hero used to carry a chip and a "Full
        # checklist" link as well, then a "Set up Agnes" CARD that rendered
        # above the input in this state and below it in every other — three
        # routes into the same job, and a page whose slot order depended on
        # instance state.
        assert 'class="cld-act"' in text, "the zero state's one action is missing"
        assert "cld-door" not in text, "the retired setup card is back"
        _act = text.split('class="cld-act"', 1)[1].split("</p>", 1)[0]
        assert "btn btn-primary" in _act, "…and it is a filled design-system button"
        # That button is the CONNECT action, never the journey's current step:
        # `admin_notice.cta` can read "Invite people" on a partly-set-up
        # instance, which is incoherent beside "nothing is registered yet".
        # Scoped to the action, not the document: the rail's setup-chain row
        # lists every step by name — "Invite people" among them — which is
        # correct there and says nothing about this button.
        assert "Invite people" not in _act
        assert "/admin/data-sources?add=" in text
        # The composer must not advertise the one thing that cannot work here.
        assert "summarize revenue trends" not in text, "the zero state still offers a data example"
        # The retired panel's framing must not come back with it.
        for retired in ('class="cset"', "of 6 done", "Do this next", 'class="cset-steps"'):
            assert retired not in text, f"the retired setup-panel framing is back: {retired}"
        # The composer is still the page's point.
        assert 'id="chat-input"' in text

    def test_zero_state_offers_only_answerable_starters(self, web_client, admin_cookie, monkeypatch):
        """The four data starters must not be offered where they cannot work.

        "Compare revenue trends" against an instance with no reachable tables
        can only apologise. The renderer picks its set from the server-rendered
        capability snapshot, so the page has to ship that snapshot with a
        truthful `tables_total` for the swap to happen at all — this asserts the
        SIGNAL, since the swap itself is in chat_dashboard.js.
        """
        self._enable_chat(web_client, monkeypatch)
        text = web_client.get("/chat", cookies=admin_cookie, follow_redirects=False).text
        assert '"tables_total": 0' in text, "the snapshot must tell the dashboard there is no data"
        assert '"is_admin": true' in text, "…and who is looking, so it offers connect vs ask-for-access"

    def test_admin_notice_is_silent_once_tables_are_registered(self, web_client, admin_cookie, monkeypatch):
        """Gated on the FACT, not on chain completion — so it goes quiet as soon
        as there is data, without ever implying setup is finished."""
        self._enable_chat(web_client, monkeypatch)
        self._tables_registered(monkeypatch)
        text = web_client.get("/chat", cookies=admin_cookie, follow_redirects=False).text
        assert "Set up Agnes for your team" not in text
        # …and the page itself is unchanged: it is the same landing page for
        # everyone, which is the point of retiring the two-hero split. With the
        # cards gone the zero state's ONE action is what disappears with the
        # notice — nothing else on the landing is gated on instance state.
        assert 'class="cld-act"' not in text, "the zero state's action outlived the fact"
        # The ordinary landing's title is the AGENT IDENTITY — an <h1> around
        # the switcher — not `.rdb-ask-heading`, which is now the zero state's
        # own heading and disappears with it.
        assert '<h1 class="cld-identity">' in text
        assert 'class="rdb-ask-heading"' not in text
        assert 'id="chat-input"' in text

    def test_embedded_landing_leaves_the_h1_to_the_page_around_it(self, web_client, admin_cookie, monkeypatch):
        self._enable_chat(web_client, monkeypatch)
        self._tables_registered(monkeypatch)
        text = web_client.get("/chat?embedded=1", cookies=admin_cookie, follow_redirects=False).text
        assert '<h2 class="cld-identity">' in text
        assert '<h1 class="cld-identity">' not in text

    def test_non_admin_never_sees_the_admin_notice(self, web_client, monkeypatch):
        """A member cannot act on it, so it would be a dead end."""
        from argon2 import PasswordHasher

        from src.db import get_system_db
        from src.repositories.users import UserRepository

        conn = get_system_db()
        UserRepository(conn).create(
            id="member1",
            email="member@test.com",
            name="Member",
            password_hash=PasswordHasher().hash("MemberPass1!"),
        )
        conn.close()
        self._enable_chat(web_client, monkeypatch)
        # A member has no CHAT grant in this fixture, so /chat would 302 to home
        # and every "not in text" assertion below would pass against an empty
        # body — proving nothing. Let them through the gate so the test actually
        # exercises the render.
        from app.auth import access

        monkeypatch.setattr(access, "can_access", lambda *a, **k: True)

        resp = web_client.post("/auth/token", json={"email": "member@test.com", "password": "MemberPass1!"})
        assert resp.status_code == 200, f"member login failed: {resp.text}"
        cookie = {"access_token": resp.json()["access_token"]}
        page = web_client.get("/chat", cookies=cookie, follow_redirects=False)
        assert page.status_code == 200, f"member did not reach /chat: {page.status_code}"
        text = page.text
        assert "Set up Agnes for your team" not in text, "a non-admin was shown the admin notice"
        assert "cset-devsw" not in text, "a non-admin was shown the dev audience switch"
        # They get the same landing page as everyone else — and no admin-only
        # card in place of one, which is what the member's "See what Agnes
        # knows" door used to be.
        assert 'class="cld-identity"' in text, "a member gets no agent identity"
        assert "cld-door" not in text
        assert 'class="cld-act"' not in text

    def test_dev_preview_member_hides_the_admin_notice(self, web_client, admin_cookie, monkeypatch):
        """`?preview=member` under LOCAL_DEV_MODE lets one account look at the
        other audience's landing page — the reason the switch exists."""
        self._enable_chat(web_client, monkeypatch)
        self._dev_mode(monkeypatch)
        text = web_client.get("/chat?preview=member", cookies=admin_cookie, follow_redirects=False).text
        assert "Set up Agnes for your team" not in text, "?preview=member did not suppress the admin notice"
        # The switch stays on screen so the view is escapable and labelled. It
        # moved out of this page's markup and into the base layout — inline it
        # read as product chrome, and its links could only point back at /chat.
        assert "data-devsw" in text
        assert "your data and permissions are unchanged" in text

    def test_dev_preview_empty_forces_the_notice_without_touching_data(self, web_client, admin_cookie, monkeypatch):
        """`?preview=empty` renders the no-data notice on an instance that has
        data, so the state can be reviewed without registering or deleting real
        tables to reach it. It fakes the RENDER only."""
        self._enable_chat(web_client, monkeypatch)
        self._dev_mode(monkeypatch)
        self._tables_registered(monkeypatch)  # …so the notice would normally be silent
        text = web_client.get("/chat?preview=empty", cookies=admin_cookie, follow_redirects=False).text
        assert "Set up Agnes for your team" in text
        assert "answers from general knowledge" in text
        # The forced state must force the DATA signal too, or the heading sits
        # above four suggestions that need data — a state no instance can be in.
        assert '"tables_total": 0' in text

    def test_dev_preview_is_inert_without_local_dev_mode(self, web_client, admin_cookie, monkeypatch):
        """The switch must not be a production surface. Off the dev gate every
        value is ignored outright — not half-honoured — and the toggle is not
        rendered at all, so nothing advertises a view it won't give."""
        self._enable_chat(web_client, monkeypatch)
        self._tables_registered(monkeypatch)
        # No _dev_mode() call: this is the default, production-shaped path.
        for value in ("member", "empty"):
            text = web_client.get(f"/chat?preview={value}", cookies=admin_cookie, follow_redirects=False).text
            assert "cset-devsw" not in text, f"the dev switch rendered outside LOCAL_DEV_MODE (?preview={value})"
            assert "Set up Agnes for your team" not in text, f"?preview={value} was honoured outside LOCAL_DEV_MODE"

    def test_dev_preview_rejects_an_unknown_value(self, web_client, admin_cookie, monkeypatch):
        """Anything but the known values falls back to the real view rather than
        to an arbitrary branch."""
        self._enable_chat(web_client, monkeypatch)
        self._dev_mode(monkeypatch)
        self._tables_registered(monkeypatch)
        text = web_client.get("/chat?preview=wat", cookies=admin_cookie, follow_redirects=False).text
        assert "Set up Agnes for your team" not in text

    def test_rail_dashboard_actions_section(self, web_client, admin_cookie, monkeypatch):
        """One Suggested-next-actions section below the composer: list +
        loading + empty-state elements are all server-rendered (js toggles
        them), and there are no department/role tabs."""
        self._enable_chat(web_client, monkeypatch)
        resp = web_client.get("/chat", cookies=admin_cookie)
        assert resp.status_code == 200
        text = resp.text
        assert 'id="rdb-actions-loading"' in text
        # No empty panel. "No suggested actions yet — add more relevant sources
        # to your Stack" was a dead end for a member, who cannot add any; when
        # there is nothing to suggest the section collapses and the hero's
        # reach line carries the reason.
        assert 'id="rdb-actions-empty"' not in text
        assert "No suggested actions yet" not in text
        # js/chat_dashboard.js drives the list through chat.js's one flow.
        assert "js/chat_dashboard.js" not in text  # loaded via chat.js import, not a script tag

    def test_rail_nav_new_chat_active_on_empty_chat(self, web_client, admin_cookie, monkeypatch):
        """New chat carries the `.on` active state (folded over from the retired
        Dashboard item) exactly while the pre-conversation state is showing —
        /chat with no session deep link."""
        self._enable_chat(web_client, monkeypatch)
        # Empty /chat → New chat is active.
        resp = web_client.get("/chat", cookies=admin_cookie)
        assert resp.status_code == 200
        assert re.search(r'class="rail-i[^"]*\bon\b[^"]*"\s+id="new-chat"', resp.text)
        # Deep-linked into a conversation → New chat is not active, and carries
        # no standing tint of its own either (test_new_chat_is_an_ordinary_row),
        # so the row is genuinely plain.
        resp = web_client.get("/chat?session=abc", cookies=admin_cookie)
        assert resp.status_code == 200
        assert not re.search(r'class="rail-i[^"]*\bon\b[^"]*"\s+id="new-chat"', resp.text)


class TestStackWorkspace:
    @pytest.mark.parametrize("layout", ["topnav", "rail"])
    def test_stack_page_redirects_to_library_in_stack_view(self, web_client, admin_cookie, monkeypatch, layout):
        """Unconditional — unlike /corporate-memory and /apps (#1278), there
        is no legacy My-Stack template kept alive for topnav, so the redirect
        must fire under every layout, not just rail."""
        if layout == "topnav":
            monkeypatch.delenv("AGNES_UI_LAYOUT", raising=False)
        else:
            monkeypatch.setenv("AGNES_UI_LAYOUT", layout)
        resp = web_client.get("/stack", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/library?stack=in_stack"


class TestCatalogRecommendations:
    """Catalog reshape: the Catalog surfaces ONLY resources the caller does
    not already have. Auto-membership puts every granted package in the
    caller's stack the moment it's granted, so a granted package appears
    ONLY on My Stack — never on /catalog (not in the addable grids, and not
    in the "Recommended for you" row, which stays empty for granted
    content). The download-a-local-copy action for a granted-but-not-yet-
    materialized package lives on My Stack, not here."""

    @pytest.fixture(autouse=True)
    def _auto_membership_mode(self, monkeypatch):
        """The reshape is auto-membership behavior, opt-in since the classic
        subscribe model became the default again (spec
        2026-08-07-default-chrome-ux-parity)."""
        monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")


class TestPaperThemeAssets:
    """The paper value must resolve to real CSS, not a silent no-op."""

    def test_paper_block_covers_core_ds_tokens(self):
        css = open("app/web/static/css/design-tokens.css").read()
        block = re.search(r':root\[data-theme="paper"\]\s*\{(.*?)\n\}', css, re.DOTALL)
        assert block, "paper block missing"
        body = block.group(1)
        for token in (
            "--ds-primary:",
            "--ds-bg:",
            "--ds-surface:",
            "--ds-border:",
            "--ds-text-primary:",
            "--primary:",  # legacy compat shim
            "--background:",  # legacy compat shim
        ):
            assert token in body, f"paper theme must override {token}"

    def test_bases_load_rail_and_paper_sheets(self):
        for base in ("app/web/templates/base_ds.html", "app/web/templates/base.html"):
            html = open(base).read()
            assert "css/rail.css" in html, f"{base} must load rail.css"
            assert "css/paper-skin.css" in html, f"{base} must load paper-skin.css"
            assert "css/detail-page.css" in html, f"{base} must load detail-page.css"

    def test_detail_page_sheet_loads_before_head_extra(self):
        """The detail pages emit `detail.styles()` from `head_extra`, so the
        shared sheet must be linked ABOVE that block — otherwise every rule
        it overrides would lose the cascade to a per-page <style>."""
        for base in ("app/web/templates/base_ds.html", "app/web/templates/base.html"):
            html = open(base).read()
            assert html.index("css/detail-page.css") < html.index("{% block head_extra %}"), (
                f"{base} must link detail-page.css before the head_extra block"
            )

    @staticmethod
    def _selectors(path: str) -> list[str]:
        """Rule selectors from a flat CSS sheet — comments stripped,
        at-rules (@media/@supports wrappers) skipped; rules nested in
        at-rule bodies still surface as ordinary selectors.

        `@keyframes` bodies are dropped whole: their `from` / `to` / `50%`
        stops are parsed as selectors by the scan below, and a keyframe stop
        can no more carry a theme scope than it can carry a class."""
        css = re.sub(r"/\*.*?\*/", "", open(path).read(), flags=re.DOTALL)
        css = re.sub(r"@(?:-\w+-)?keyframes\s+[\w-]+\s*\{(?:[^{}]|\{[^{}]*\})*\}", "", css)
        raw = re.findall(r"(?:^|[{}])\s*([^{}]+?)\s*\{", css)
        return [s.strip() for s in raw if s.strip() and not s.strip().startswith("@")]

    @pytest.mark.parametrize(
        ("path", "scope"),
        [
            pytest.param("app/web/static/css/rail.css", 'html[data-ui-layout="rail"]', id="rail_css"),
            pytest.param("app/web/static/css/paper-skin.css", '[data-theme="paper"]', id="paper_skin"),
            pytest.param("app/web/static/css/detail-page.css", '[data-theme="paper"]', id="detail_page"),
            pytest.param("app/web/static/css/trustmark.css", '[data-theme="paper"]', id="trustmark_css"),
        ],
    )
    def test_sheet_rules_are_scoped(self, path, scope):
        for sel in self._selectors(path):
            assert scope in sel, f"{path} selector not scoped to {scope}: {sel!r}"

    def test_keyframe_stops_are_not_mistaken_for_selectors(self):
        """Guard on the guard: without the @keyframes strip, a stop like
        `from {` parses as an unscoped selector, which would fail the scoping
        test above for a reason that has nothing to do with scoping."""
        selectors = self._selectors("app/web/static/css/detail-page.css")
        assert selectors, "selector scan returned nothing — the regex broke"
        assert "from" not in selectors and "to" not in selectors


class TestSharedDetailLayout:
    """One editorial layout for every resource type.

    A detail page is: a header on the page ground (no gradient slab, no
    nested frosted panel), a resource-type badge beside the title, and a
    two-column shell with a sticky right rail. (Wave 0, 2026-08 legacy
    retirement, deleted the frozen pre-redesign ``*_legacy.html`` copies this
    class used to guard against leaking onto a default instance — there is
    only this layout now.)"""

    def test_default_instance_renders_no_ds_trust_marker(self, web_client, admin_cookie, monkeypatch):
        """A default instance shows its OWN trust spelling, never `.ds-trust`.

        This assertion belongs next to the one below and its absence is exactly
        how the leak shipped: that test pins the absence of `detail-cols`,
        `detail-aside` and `detail-type`, so the trust pill sailed through the
        one test written to protect the default hero.
        """
        monkeypatch.delenv("AGNES_INSTANCE_THEME", raising=False)
        for path in ("/library", "/catalog"):
            resp = web_client.get(path, cookies=admin_cookie)
            assert resp.status_code == 200, path
            # Match the EMITTED markup, not the string: the page's own CSS
            # comments legitimately name the class while explaining where the
            # markers went.
            assert 'class="ds-trust' not in resp.text, (
                f"{path} leaked the paper-only trust marker into the default theme"
            )


class TestResourceColourTokens:
    """One semantic accent per resource type, consumed product-wide through
    the `--ds-kind-*` aliases rather than by any page directly."""

    RESOURCES = ("data", "skill", "plugin", "file", "collection", "agent", "memory", "recipe")

    @staticmethod
    def _tokens_css() -> str:
        return open("app/web/static/css/design-tokens.css").read()

    def test_every_resource_has_the_full_three_role_set(self):
        css = self._tokens_css()
        for resource in self.RESOURCES:
            for role in ("ink", "soft", "line"):
                token = f"--ds-resource-{resource}-{role}:"
                assert token in css, f"resource colour system is missing {token}"

    def test_dark_theme_flips_both_halves_of_every_pair(self):
        """A resource tint is a near-white fill in light mode. Under dark it
        has to be re-derived, or the accent ink lands on a light fill while
        the page around it went dark."""
        css = self._tokens_css()
        # More than one dark block exists (the brand-variant one included), so
        # scan them all rather than assuming which of them declares these.
        joined = "\n".join(
            m.group(1) for m in re.finditer(r':root\[data-theme="dark"\][^{]*\{(.*?)\n\}', css, re.DOTALL)
        )
        assert joined, "no dark theme block found"
        for resource in self.RESOURCES:
            assert f"--ds-resource-{resource}-ink:" in joined, f"{resource} ink not re-derived under dark"
            assert f"--ds-resource-{resource}-soft:" in joined, f"{resource} tint not re-derived under dark"

    def test_paper_routes_kind_aliases_onto_the_resource_family(self):
        """The remap is the whole distribution mechanism: every existing
        consumer reads `--ds-kind-*`, so pointing those at `--ds-resource-*`
        under paper is what carries the palette to the Library table, the
        cards, the detail pages, search results and the Stack at once."""
        css = self._tokens_css()
        block = re.search(r':root\[data-theme="paper"\]\s*\{(.*?)\n\}', css, re.DOTALL)
        assert block, "paper block missing"
        body = block.group(1)
        for kind, resource in (
            ("data", "data"),
            ("skill", "skill"),
            ("plugin", "plugin"),
            ("file", "file"),
            ("library", "collection"),  # `library` is the scaffold's name for a collection
            ("agent", "agent"),
            ("memory", "memory"),
            ("recipe", "recipe"),
        ):
            assert f"--ds-kind-{kind}: var(--ds-resource-{resource}-ink);" in body, (
                f"paper must alias --ds-kind-{kind} onto the {resource} resource colour"
            )

    def test_default_theme_keeps_its_original_kind_hues(self):
        """The palette is opt-in. A default (blue) instance must still resolve
        the pre-redesign hues, so the remap may only live in the paper block."""
        css = self._tokens_css()
        # The unscoped `:root` is split across several append-only blocks.
        globals_ = "\n".join(m.group(1) for m in re.finditer(r"^:root\s*\{(.*?)\n\}", css, re.DOTALL | re.MULTILINE))
        assert "--ds-kind-data: #185a57;" in globals_, "default data hue changed"
        assert "--ds-kind-plugin: #391c57;" in globals_, "default plugin hue changed"
        assert "--ds-kind-library: #0a5aa8;" in globals_, "default collection hue changed"
        assert "--ds-kind-skill: #0e7c57;" in globals_, "default skill hue changed"
        assert "--ds-kind-memory: #523410;" in globals_, "default memory hue changed"


class TestDetailPageTemplateIsShared:
    """Every resource detail page is the SAME template, not nine lookalikes.

    The point of `macros/_detail.html` is that a reader meets one page shape
    on a data package, a plugin, a skill, an agent, a file, a collection and a
    memory domain — same header, same container language, same rail, same
    place for every shared concept. Two things drift without a guard:

      1. a page keeps hand-writing its own header (the marketplace pages did
         exactly this, for the sake of four hydration hooks, and lost the
         type badge, the rail and the overflow menu in the process), and
      2. a page opts out of the panels container language, so it renders
         borderless sections beside another page's panels.

    (Wave 0, 2026-08 legacy retirement, deleted the frozen pre-redesign
    ``*_legacy.html`` copies this class used to guard against leaking onto a
    default instance — there is only this template now.)
    """

    # (path-builder key, the type badge the header must print)
    PAPER_PAGES = (("/marketplace/curated/agnes-builtin/agnes-analyst", "Plugin"),)

    def test_every_detail_page_speaks_the_panels_language(self, web_client, admin_cookie, monkeypatch):
        """`detail--panels` is the scaffold's shared default, not a per-page
        opt-in — a default each page has to remember to ask for is a default
        that drifts."""
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
        path = "/marketplace/curated/agnes-builtin/agnes-analyst"
        resp = web_client.get(path, cookies=admin_cookie)
        assert resp.status_code == 200, path
        assert "detail--panels" in resp.text, f"{path} is not on the shared container language"
        assert "detail-cols" in resp.text, f"{path} is missing the two-column shell"
        assert "detail-aside" in resp.text, f"{path} is missing the rail"

    def test_the_marketplace_pages_render_through_the_shared_hero(self, web_client, admin_cookie, monkeypatch):
        """They used to hand-write the header. The tell is the type badge and
        the overflow menu, which only the shared hero emits."""
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
        text = web_client.get("/marketplace/curated/agnes-builtin/agnes-analyst", cookies=admin_cookie).text
        assert 'class="detail-type"' in text, "the plugin header must name the resource type"
        assert ">Plugin<" in text
        assert '<details class="detail-menu">' in text, "secondary actions belong in the overflow menu"
        # The hydration hooks survived the move onto the shared hero.
        assert 'id="hero-name"' in text
        assert 'id="hero-icon"' in text
        assert 'id="details-list"' in text

    def test_shared_concepts_use_one_component_each(self):
        """Sharing, versions, the admin ladder and 'what is inside this' are
        defined once in the scaffold. A page that re-specifies one of them
        locally is how two surfaces come to disagree about the same fact."""
        scaffold = open("app/web/templates/macros/_detail.html").read()
        for macro in (
            "macro visibility_chip(",
            "macro side_sharing(",
            "macro version_timeline(",
            "macro store_menu(",
            "macro objects(",
        ):
            assert macro in scaffold, f"the shared scaffold is missing `{macro}`"

        # The store-entity action ladder existed twice, byte-similar, on the
        # plugin and the skill/agent pages. Neither may rebuild it.
        for page in (
            "app/web/templates/marketplace_plugin_detail.html",
            "app/web/templates/marketplace_item_detail.html",
        ):
            assert "detail.store_menu(" in open(page).read(), (
                f"{page} must reach the Edit/Archive/Hard-delete ladder through the shared macro"
            )


class TestRedesignedPageContracts:
    """The redesigned surfaces the topnav/classic chrome used to keep a
    parity twin for (Wave 0, 2026-08 legacy retirement, deleted that twin —
    ``library_legacy.html``, ``marketplace_legacy.html``, the classic /chat
    composer/sidebar/tour, ``profile_legacy.html``, ``me_activity_legacy.html``,
    ``agents_legacy.html``, ``me_cowork_legacy.html`` are all gone, and
    ``/catalog`` collapsed onto ``catalog_unified.html`` unconditionally).
    What remains is what every instance renders now:

    - ``/library``: the unified Library (``id="lib-search"``)
    - ``/marketplace``: one Browse shelf
    - ``/chat``: the composer "+" upload menu, the rail's own onboarding
      card (NOT the retired topnav sidebar's ``#chat-journey`` slot), the
      conversation row menu, and no legacy tour overlay
    """

    def test_marketplace_browse_folds_into_the_library(self, web_client, admin_cookie, monkeypatch):
        """The Marketplace browse shell folds into the Library.

        Its Browse and My Stack tabs were "everything there is" and "what I
        have" over store entities and curated plugins the Library already
        lists — the same pair the Library now asks of one list: `?tab=my`
        maps to `scope=mine` (the In stack segment) and the browse tab to
        `scope=available` (the "Not in stack yet" filter), so an old link
        lands where it meant to. The store itself is untouched: every
        detail, edit and submission route under /marketplace still renders.
        """
        resp = web_client.get("/marketplace", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/library?scope=available"

        mine = web_client.get("/marketplace?tab=my", cookies=admin_cookie, follow_redirects=False)
        assert mine.status_code == 302
        assert mine.headers["location"] == "/library?scope=mine"

    def _chat(self, web_client, admin_cookie):
        """GET /chat with chat enabled AND explicitly granted to the Admin
        group — ``can_chat`` (the rail card's gate) deliberately reads the
        explicit grant, not god-mode."""
        import uuid

        from src.db import get_system_db

        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        conn = get_system_db()
        try:
            gid = conn.execute("SELECT id FROM user_groups WHERE name = 'Admin'").fetchone()[0]
            already = conn.execute(
                "SELECT 1 FROM resource_grants WHERE group_id = ? AND resource_type = 'chat'", [gid]
            ).fetchone()
            if not already:
                conn.execute(
                    "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
                    "requirement, assigned_at, assigned_by) "
                    "VALUES (?, ?, 'chat', 'chat', 'available', CURRENT_TIMESTAMP, 'test')",
                    [str(uuid.uuid4()), gid],
                )
        finally:
            conn.close()
        return web_client.get("/chat", cookies=admin_cookie)

    def test_chat_keeps_upload_menu_and_row_menu(self, web_client, admin_cookie, monkeypatch):
        """The composer "+" menu and the row menu render on the page."""
        resp = self._chat(web_client, admin_cookie)
        assert resp.status_code == 200
        assert 'id="chat-plus-menu"' in resp.text
        assert "chat_row_menu.js" in resp.text
        assert 'id="chat-copy-transcript"' in resp.text

    def test_the_two_setup_surfaces_never_share_the_rail_and_never_share_a_name(
        self, web_client, admin_cookie, monkeypatch
    ):
        """One job per reader, and the words still have to tell them apart.

        The rail used to carry both at once — an admin got the analyst
        checklist plus a setup prompt — and before that it hid the analyst one
        behind a `data-chain-alternate` switch, which cost an analyst-admin
        their onboarding outright. Neither is right. The two are a sequence:
        the rail carries whichever job is this reader's now, and the analyst
        checklist arrives when setup is done rather than never.

        The naming rule survives all of it, because /chat's hero can still show
        the INSTANCE chain while the rail shows a personal one. "Set up Agnes"
        is what an admin does to the instance; "Getting started" is what anyone
        does with the product. Neither may borrow the other's words.
        """
        import app.web.router as _router

        # A settled instance: the analyst checklist is this admin's job now.
        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)
        resp = self._chat(web_client, admin_cookie)
        assert resp.status_code == 200
        rail = resp.text.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]

        assert 'id="railGetStarted"' in rail
        assert "data-chain-alternate" not in rail
        assert ">Getting started<" in rail
        # …and it does not borrow the instance chain's name.
        assert "Continue setup" not in rail
        assert "Set up Agnes" not in rail
        # The rail never carries both jobs at once.
        assert "rail-setup" not in rail

    def test_the_analyst_journey_is_untouched_for_a_non_admin(self):
        """The narrowing keys off `admin_setup`, which the chat route computes
        only for an admin — so a member's render is bit-for-bit unchanged.

        Asserted on the template condition itself rather than through a second
        seeded user: the condition IS the contract, and a member fixture would
        test the seeding as much as the rule.
        """
        from jinja2 import Environment

        env = Environment()
        pill = env.from_string("{% if not (admin_setup and not admin_setup.complete) %}PILL{% else %}NONE{% endif %}")
        flag = env.from_string("{% if admin_setup and not admin_setup.complete %}FLAG{% else %}NONE{% endif %}")
        # A non-admin never gets `admin_setup` at all.
        assert pill.render() == "PILL"
        assert flag.render() == "NONE"
        assert pill.render(admin_setup=None) == "PILL"
        # An admin who has finished is, for this purpose, just a user again.
        done = {"done": 6, "total": 6, "complete": True}
        assert pill.render(admin_setup=done) == "PILL"
        assert flag.render(admin_setup=done) == "NONE"
        # Only the unfinished admin yields.
        mid = {"done": 2, "total": 6, "complete": False}
        assert pill.render(admin_setup=mid) == "NONE"
        assert flag.render(admin_setup=mid) == "FLAG"

    # ── Wave 2 (spec 2026-08-07-default-chrome-ux-parity): the page rewrites. ──

    def test_activity_is_the_redesigned_page(self, web_client, admin_cookie, monkeypatch):
        resp = web_client.get("/me/activity", cookies=admin_cookie)
        assert resp.status_code == 200
        assert "Sessions, token usage, data access, and sync activity" not in resp.text

    def test_ai_connector_stays_consolidated(self, web_client, admin_cookie, monkeypatch):
        resp = web_client.get("/me/ai-connector", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/how-it-works#connect"


class TestDetailPageParity:
    """The redesign restructured seven DETAIL templates in place (the
    kind-coloured hero + columns anatomy from ``macros/_detail.html``).

    The ``_detail_template()`` switch and the frozen ``<name>_legacy.html``
    copies it served on a default (topnav) instance were removed in Wave 0
    legacy retirement (2026-08) — every render site now serves the
    redesigned template unconditionally. The unit test on the old switch and
    the closed-set static sweep over the seven frozen copies went with them.
    What remains: for the two cheaply-seedable pages (collection + catalog
    table), a live-render check that the shared ``detail-page`` template is
    what actually renders and the retired legacy layout does not leak back
    in — no "topnav" branch to compare against any more, just the one
    template every instance serves — and
    ``test_the_live_detail_page_keeps_the_invariant`` below, which is NOT
    legacy-chrome leftover: rail-only chrome means these live templates are
    what every instance renders now, so the three prior production
    regressions it guards (#1177, #1178, the per-file entry point) matter
    more than before, not less.
    """

    #: Behaviours that must hold on the live (redesigned) detail templates —
    #: each one a prior production regression, restated as the token that
    #: implements the fix. Add a row whenever a fix has to reach one of these
    #: pages, so a later edit can't silently drop it again.
    FORKED_PAIR_INVARIANTS = (
        (
            "marketplace_plugin_detail",
            "own_private",
            "#1177 — the author's own Private row sits at 'hidden' and must stay deletable",
        ),
        ("marketplace_item_detail", "own_private", "#1177 — same gate on the skill/agent page"),
        (
            "marketplace_plugin_detail",
            "d.installable !== true",
            "#1178 — install is gated on the server-resolved flag, not on the status alone",
        ),
        ("marketplace_item_detail", "d.installable !== true", "#1178 — same gate on the skill/agent page"),
        (
            "library_detail",
            "/f/",
            "the per-file page's only entry point — without it, "
            "`/library/<slug>/f/<id>` is reachable only by typing the URL",
        ),
        (
            "data_app_detail",
            "app.state_detail",
            "a failed deploy records WHY in state_detail, and the page is where an operator "
            "looks next — a bare `error` badge sent one investigation at a healthy sidecar",
        ),
    )

    def _seed_collection(self, web_client, admin_cookie, name):
        r = web_client.post("/api/collections", json={"name": name}, cookies=admin_cookie)
        assert r.status_code == 201, r.text
        return r.json()

    def test_library_detail_renders_the_shared_detail_page(self, web_client, admin_cookie):
        """No layout knob left to flip — rail is the only chrome (Wave 0,
        2026-08 legacy retirement) — so every collection detail page renders
        through the shared ``detail-page`` anatomy (``macros/_detail.html``),
        never the retired ``lib-sec`` layout ``library_detail_legacy.html``
        used to serve."""
        col = self._seed_collection(web_client, admin_cookie, "Parity Files")
        resp = web_client.get(f"/library/{col['slug']}", cookies=admin_cookie)
        assert resp.status_code == 200
        assert 'class="detail-page"' in resp.text, "the shared detail template must render"
        assert 'class="lib-sec"' not in resp.text, "the retired legacy collection layout must not leak back in"


class TestSidebarShortcutsMenusAndCounts:
    def _enable_chat(self, web_client, monkeypatch):
        from app.auth import access
        import app.web.router as _router

        monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)

    def _page(self, web_client, admin_cookie, path="/library"):
        return web_client.get(path, cookies=admin_cookie).text


    def _dialog(self, page):
        return page.split('<dialog class="rail-shortcuts" id="rail-shortcuts"', 1)[1].split("</dialog>", 1)[0]



    def test_new_chat_has_a_shortcut_that_works_while_typing(self):
        js = Path("app/web/static/js/rail_menu.js").read_text()
        handler = js.split("function startNewChat(e) {", 1)[1].split("\n  }\n", 1)[0]
        assert '"KeyO"' in handler and "e.shiftKey" in handler
        assert "isTyping" not in handler
        assert "modalOpen()" in handler
        assert 'getElementById("new-chat")' in handler and "link.click()" in handler
        assert 'document.addEventListener("keydown", startNewChat);' in js






