"""The /chats page — the conversation inventory the rail now links out to.

Three contracts are guarded here:

  1. **The page.** Chat-gated exactly like /chat, server-rendered, and every row
     carries the `data-*` the shared client-side toolbar filters and sorts over —
     including the pipe-separated `data-buckets` set that makes All / Pinned /
     Shared / Archived work without archived rows leaking into the other three.
  2. **The two new endpoints.** Archive is a named, reversible state
     (`PUT /sessions/{id}/archived`) and Delete actually deletes
     (`DELETE /sessions/{id}/permanent`) — the distinction the page's row menu
     and bulk bar promise. Both ownership-gated 404, never 403.
  3. **The rail is a working set.** Pinned + a capped Recent feed + one link out,
     with pins never capped.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.chat.types import Surface

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
RAIL_JS = STATIC / "js" / "rail_history.js"
CHAT_JS = STATIC / "js" / "chat.js"
PAGE_JS = STATIC / "js" / "chats_page.js"
MENU_JS = STATIC / "js" / "components" / "chat_row_menu.js"
TOOLBAR_JS = STATIC / "js" / "filter_toolbar.js"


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
    # shared_app does not run the startup hook that normally builds these (the
    # TestClient is used without its lifespan, like every other web-page test
    # here), so wire the two pieces the page + its endpoints read: a real repo
    # over the test system DB, and a manager whose only method they touch is
    # `kill` (archive and delete both stop the sandbox first).
    from src.db import get_system_db

    from app.chat.persistence import ChatRepository

    app.state.chat_repo = ChatRepository(get_system_db())

    async def _kill(chat_id, reason=None):
        return None

    app.state.chat_manager = SimpleNamespace(kill=_kill)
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


def _enable_chat(web_client, monkeypatch):
    """can_chat = chat enabled AND an explicit CHAT grant (admin god-mode does
    not short-circuit has_explicit_grant, so it is patched)."""
    import app.auth.access as access

    monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
    web_client.app.state.chat_config = SimpleNamespace(enabled=True)


def _seed(
    web_client,
    *,
    title,
    pinned=False,
    archived=False,
    messages=0,
    email="admin@test.com",
    agent_id=None,
    surface=Surface.WEB,
):
    repo = web_client.app.state.chat_repo
    s = repo.create_session(user_email=email, surface=surface, title=title, agent_id=agent_id)
    for i in range(messages):
        repo.append_message(session_id=s.id, role="user" if i % 2 == 0 else "assistant", content="hi")
    if pinned:
        repo.set_pinned(s.id, True)
    if archived:
        repo.archive_session(s.id)
    return s.id


def _row(html: str, session_id: str) -> str:
    """The one row's opening tag for a session — enough to assert its data-*.

    A <div>, not a <tr>: the list is deliberately not a table (see the note in
    chats.html), and the filter engine works over any element set."""
    m = re.search(r"<div[^>]*data-item-id=\"" + re.escape(session_id) + r"\"[^>]*>", html)
    assert m, f"no row rendered for {session_id}"
    return m.group(0)


# ── Who answered ──────────────────────────────────────────────────────────


class TestTheAgentCell:
    """WHO answered, on each row of the inventory.

    This page shipped a bug worth naming: it resolved agent names through
    `list_for_user`, which filters SOFT-DELETED agents out, so a conversation
    with a removed agent fell through to a "Default agent" label — the same
    label a conversation with no agent got. Two different facts rendered as
    one, and the one they rendered as was false for the first. The resolution
    now lives in `app/chat/agent_display.py`, shared with the rail's list.
    """

    def _agent_cell(self, html: str, sid: str) -> str:
        """The row's agent cell — the mark plus the name."""
        row_start = html.index(f'data-item-id="{sid}"')
        cell_start = html.index('class="ch-agent"', row_start)
        return html[cell_start : html.index("</span>", html.index("</span>", cell_start) + 1) + 7]

    def _agent(self, web_client, uid="admin1", **kw):
        from src.repositories import agents_repo

        agents_repo().create(owner_user_id=uid, **kw)
        return kw["id"]

    @staticmethod
    def _seeded_default(web_client):
        from src.repositories import agents_repo

        return agents_repo().get_or_create_default("admin1")["id"]

    def test_a_named_agent_wears_its_own_initials(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        sid = _seed(web_client, title="Q3 churn", agent_id="agt_dh")

        cell = self._agent_cell(web_client.get("/chats", cookies=admin_cookie).text, sid)

        assert "agent-mark--named" in cell
        assert ">DH" in cell, "letters are what tell two agents apart at a glance"
        assert "Delivery Health" in cell

    def test_the_default_agent_wears_the_glyph_and_the_instance_name(self, web_client, admin_cookie, monkeypatch):
        """Its row is literally named "Default", which answers "who am I talking
        to" with the mechanism — so the instance's own brand is the answer, and
        the mark is a glyph because there is no specific agent to name."""
        _enable_chat(web_client, monkeypatch)
        from src.repositories import agents_repo

        default_id = agents_repo().get_or_create_default("admin1")["id"]
        sid = _seed(web_client, title="Which tables have no owner?", agent_id=default_id)

        cell = self._agent_cell(web_client.get("/chats", cookies=admin_cookie).text, sid)

        assert "agent-mark--default" in cell
        assert "agent-mark-ico" in cell, "the default agent wears a glyph, never letters"
        assert "Default" not in cell

    def test_a_deleted_agent_keeps_its_name_and_says_it_is_gone(self, web_client, admin_cookie, monkeypatch):
        """The regression. Agents are soft-deleted, so the name is still there
        to show; the old code threw it away and claimed the default agent."""
        _enable_chat(web_client, monkeypatch)
        from src.repositories import agents_repo

        self._agent(web_client, id="agt_rq", name="Revenue QA", slug="revenue-qa")
        agents_repo().soft_delete("agt_rq")
        sid = _seed(web_client, title="Revenue reconciliation", agent_id="agt_rq")

        cell = self._agent_cell(web_client.get("/chats", cookies=admin_cookie).text, sid)

        assert "Revenue QA" in cell
        assert "removed" in cell
        assert "agent-mark--gone" in cell

    def test_a_conversation_from_before_agents_reads_as_the_default_one(self, web_client, admin_cookie, monkeypatch):
        """A session predating `chat_sessions.agent_id`. It ran on the default
        agent — back then there was one chat and it was that one — so it wears
        the default mark and the instance's name.

        The stricter reading ("we do not know who answered") is true about the
        COLUMN and false about the world, and it left every pre-agents
        conversation with a blank where its mark belongs plus a "Not recorded"
        bucket in the agent filter."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="From before agents existed")

        cell = self._agent_cell(web_client.get("/chats", cookies=admin_cookie).text, sid)

        assert "agent-mark--default" in cell
        assert "agent-mark-ico" in cell
        assert "Not recorded" not in cell

    def test_a_preview_session_is_not_listed_at_all(self, web_client, admin_cookie, monkeypatch):
        """A /skills Preview runs as a scratch agent the builder calls "a single
        invisible row" and every agent listing filters out. Its SESSION was the
        one place that machinery reached the caller's own history, where it read
        as an ordinary chat nobody could explain."""
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_scratch", name="Template preview", slug="template-preview", status="scratch")
        sid = _seed(web_client, title="Preview scratch turn", agent_id="agt_scratch")

        html = web_client.get("/chats", cookies=admin_cookie).text

        assert sid not in html
        assert "Preview scratch turn" not in html

    def test_a_cli_session_is_not_called_automated(self, web_client, admin_cookie, monkeypatch):
        """`agnes chat <slug>` opens a `Surface.API` session exactly as a
        schedule does. Keying "nobody started this" on the SURFACE therefore
        told someone the conversation they were typing in their terminal was
        machine-generated — and dropped it out of their own sidebar."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Terminal session", surface=Surface.API)

        html = web_client.get("/chats", cookies=admin_cookie).text
        row = _row(html, sid)

        assert 'data-surface="api"' in row
        assert "CLI / API" in html, "the surface should be named plainly"
        assert "Automated" not in html, (
            "an API-surface session is labelled automated again — the transport "
            "cannot answer whether anybody started it"
        )

    def test_a_genuinely_unattended_run_says_so(self, web_client, admin_cookie, monkeypatch):
        """Which it is comes from the RUN's own trigger. `agent_runs` is
        Postgres-only, so this drives the resolver directly — on the DuckDB
        backend these tests run on it is correctly always empty."""
        import app.chat.agent_display as display

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Pipeline sweep", surface=Surface.API)
        # The router imports this inside the handler, so the source module is
        # where it is looked up at call time.
        monkeypatch.setattr(display, "unattended_session_ids", lambda ids: {sid})

        html = web_client.get("/chats", cookies=admin_cookie).text

        assert "Automated" in html


# ── The page ──────────────────────────────────────────────────────────────


class TestChatsPage:
    def test_page_is_chat_gated_like_the_chat_page(self, web_client, admin_cookie, monkeypatch):
        """No grant (or chat disabled) → bounced home, not 403: same contract as
        /chat, whose rail link is hidden for these callers too. This guards the
        direct URL hit."""
        web_client.app.state.chat_config = SimpleNamespace(enabled=False)
        resp = web_client.get("/chats", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 307, "same redirect the chat page issues"
        assert resp.headers["location"] == "/"

        # The route resolves the gate through the module at call time, so
        # patching the attribute is enough (no dependency override needed).
        import app.auth.access as access

        monkeypatch.setattr(access, "can_access", lambda *a, **k: False)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        resp = web_client.get("/chats", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 307

    def test_empty_state_names_the_thing_to_do(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert "No conversations yet" in html
        # A dead end is the one thing an empty state may not be.
        assert 'href="/chat"' in html
        # No list, no select-all, no bulk bar over nothing.
        assert 'id="ch-list"' not in html
        assert 'id="ch-select-all"' not in html

    def test_rows_carry_the_data_the_toolbar_filters_on(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Revenue deep dive", messages=4)
        html = web_client.get("/chats", cookies=admin_cookie).text
        row = _row(html, sid)
        # Search, sort keys and the lifecycle state — the whole client-side
        # contract.
        assert 'data-search="revenue deep dive' in row
        assert 'data-name="revenue deep dive"' in row
        assert "data-updated=" in row
        assert 'data-status="all|active"' in row
        assert 'data-owned="1"' in row
        # The row IS the link to the conversation.
        assert f'data-href="/chat?session={sid}"' in row
        # The agent is a filterable key on the row — it is the one fact about a
        # conversation that its title cannot give you. This fixture seeds a
        # session with no `agent_id`, which is the pre-agents case and reads as
        # the DEFAULT agent's: before that column there was one chat and it was
        # that one.
        assert 'data-agent-label="Agnes"' in row
        assert "Default agent" not in html, (
            "the old label is back — it was ALSO what a conversation with a deleted "
            "agent fell through to, which made it a false claim about who answered"
        )
        assert "Not recorded" not in html, (
            "a pre-agents conversation reads as unknown again — true of the column, "
            "false about the world, and it costs every such row its mark"
        )
        # The message count is NOT: it says nothing about which conversation this
        # is, and a column of small numbers is the kind of furniture that made
        # the list read as a table.
        assert "data-messages" not in row
        assert ">Messages<" not in html

    def test_the_row_carries_its_state_and_its_attributes_separately(self, web_client, admin_cookie, monkeypatch):
        """Two dimensions, two attributes on the row. `data-status` is the
        LIFECYCLE STATE the Show radios filter on — `active` on every live row
        (the facet's resting value, which is what keeps the archive out of the
        default list without a special case in the engine) and `all` on every
        row, so the option of that name can mean what it says.

        `data-pinned` / `data-shared` are ATTRIBUTES and stay out of it: they
        are their own toggle facets, and archiving a conversation does not unpin
        it, so a pinned archived row is real and "Pinned only" has to reach it.
        Putting them in the state set is what made "All + Shared" a combination
        with no meaning."""
        _enable_chat(web_client, monkeypatch)
        live = _seed(web_client, title="Live one")
        pinned_live = _seed(web_client, title="Pinned live one", pinned=True)
        gone = _seed(web_client, title="Old one", archived=True)
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert 'data-status="all|active"' in _row(html, live)
        assert 'data-status="all|active"' in _row(html, pinned_live)
        assert 'data-pinned="1"' in _row(html, pinned_live)
        assert 'data-status="all|archived"' in _row(html, gone)
        assert "pinned" not in _row(html, gone) and "shared" not in _row(html, gone)
        # ...and the archived one is still LISTED. Before this page there was no
        # surface that showed an archived conversation at all, which is what made
        # the old soft-delete a one-way door.
        assert "Old one" in html
        # The option tallies: `all` is the whole list because that is what the
        # option shows, and the attribute tally spans the archive because that
        # is the scope its toggle has.
        assert 'data-opt-count="all">3</span>' in html
        assert 'data-opt-count="active">2</span>' in html
        assert 'data-opt-count="archived">1</span>' in html
        assert 'data-opt-count="pinned">1</span>' in html

    def test_archiving_unpins_and_an_archived_row_never_reads_as_pinned(self, web_client, admin_cookie, monkeypatch):
        """The invariant, end to end. A pin means "keep this at the top of my
        list" and archiving means "this is not in my list", so the two cannot
        both hold: archiving clears the pin.

        The read side normalises as well, which is what makes a row written
        BEFORE this invariant conform without a data migration (the DuckDB
        schema ladder is frozen, so there is no step to carry one)."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Pinned then archived", pinned=True)
        repo = web_client.app.state.chat_repo

        html = web_client.get("/chats", cookies=admin_cookie).text
        assert 'data-pinned="1"' in _row(html, sid)

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200, r.text
        assert repo.get_session(sid).pinned_at is None, "archiving must clear the pin"

        html = web_client.get("/chats", cookies=admin_cookie).text
        row = _row(html, sid)
        assert 'data-status="all|archived"' in row
        assert "data-pinned" not in row
        # Nothing is pinned any more, so the option is not rendered at all — the
        # "an option that cannot change the list is a dead end" rule.
        assert 'data-facet="pinned"' not in html

        # A row still pinned in the database — written before the invariant —
        # is normalised on read rather than migrated. `set_pinned` is used
        # directly because the endpoint now refuses exactly this.
        repo.set_pinned(sid, True)
        assert repo.get_session(sid).pinned_at is not None, "the DB row really is pinned"
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert "data-pinned" not in _row(html, sid), "legacy pinned+archived reads as unpinned"
        assert 'data-facet="pinned"' not in html

    def test_pinning_an_archived_conversation_is_refused(self, web_client, admin_cookie, monkeypatch):
        """409, not a silent success: the API is the other way the contradictory
        state could be created. Unpinning stays allowed, so a row pinned before
        the invariant can still be tidied up."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Put away", archived=True)
        r = web_client.put(f"/api/chat/sessions/{sid}/pin", json={"pinned": True}, cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "session_archived"

        r = web_client.put(f"/api/chat/sessions/{sid}/pin", json={"pinned": False}, cookies=admin_cookie)
        assert r.status_code == 200, "unpinning an archived row must stay allowed"

        # A live conversation is unaffected.
        live = _seed(web_client, title="Still going")
        r = web_client.put(f"/api/chat/sessions/{live}/pin", json={"pinned": True}, cookies=admin_cookie)
        assert r.status_code == 200, r.text

    def test_an_option_that_cannot_change_the_list_is_not_rendered(self, web_client, admin_cookie, monkeypatch):
        """The rule the Agent and Source categories already follow. "Shared 0"
        sat in the menu as a row whose only possible effect was to empty the
        page — not a filter, a dead end.

        The WRAPPER goes with the last of its options, and it has to be the
        template that decides: a CSS guard cannot, because `:empty` is false for
        an element containing whitespace and Jinja leaves plenty — so
        `.ch-onlys:not(:empty)` matched a wrapper with zero option rows and
        painted its divider and 10px of margin over nothing."""
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="Just mine")
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert 'data-facet="pinned"' not in html, "nothing is pinned, so no Pinned only row"
        assert 'data-facet="shared"' not in html, "nothing is shared, so no Shared only row"
        assert 'class="ch-onlys"' not in html, "and no empty wrapper left behind"
        # The state radios always render: one of them is always the answer.
        for key in ("active", "archived", "all"):
            assert f'data-facet="status" value="{key}"' in html

        # One qualifying option brings the wrapper back — with a role and an
        # accessible name, so its checkboxes are announced as part of "Show"
        # the way the radios above them are.
        _seed(web_client, title="Kept handy", pinned=True)
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert 'class="ch-onlys" role="group" aria-labelledby="ch-status-label"' in html
        assert 'data-facet="pinned"' in html
        assert 'data-facet="shared"' not in html, "still nothing shared"

    def test_the_no_results_panel_does_not_point_at_views_that_no_longer_exist(self):
        """It read "Try a different search term, or another view" — there are no
        views to send anyone to since the four became two filter groups. It now
        names the two things that can actually be narrowing the list, and its
        button says what it clears (`data-fbar-reset` clears the search box too,
        which the Filter menu's own Clear deliberately does not)."""
        html = (TEMPLATES / "chats.html").read_text(encoding="utf-8")
        panel = html.split('id="ch-noresults"', 1)[1].split("</div>", 1)[0]
        assert "another view" not in panel
        assert "Try a shorter search term, or take a filter off above." in panel
        assert ">Clear search and filters<" in panel

    def test_pinned_row_is_marked_and_leads_the_list(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="Just chatting")
        pin = _seed(web_client, title="The pinned one", pinned=True)
        html = web_client.get("/chats", cookies=admin_cookie).text
        row = _row(html, pin)
        assert 'data-pinned="1"' in row
        assert 'data-status="all|active"' in row, "pinned is an attribute, not a state"
        # Pinned first, the same order the rail uses, so the page opens on the
        # ordering the caller already knows.
        assert html.index("The pinned one") < html.index("Just chatting")

    def test_the_show_block_is_two_groups_in_the_filter_menu(self, web_client, admin_cookie, monkeypatch):
        """The FIRST thing in the Filter popover, and TWO groups rather than one
        list of four — because the four were never four of a kind.

        `Archived` is a lifecycle STATE (live or archived, never both, hidden
        until asked for); `Pinned` and `Shared` are ATTRIBUTES a conversation
        carries on either side of it. Crammed into one control they produced
        combinations that answer nothing — as segments (exactly one on) "my
        pinned ones in the archive" was unaskable; as one OR-group `All` was a
        superset of `Shared`, so ticking both said nothing extra. Now: radios for
        the state, checkboxes for the attributes, ANDed. The engine is executed
        over these values in tests/test_web_chats_filter_clear.py."""
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="Something", pinned=True)
        html = web_client.get("/chats", cookies=admin_cookie).text
        menu = html.split('id="ch-filter-menu"', 1)[1].split("</div>\n    </div>", 1)[0]
        for key, label in (("active", "Active"), ("archived", "Archived"), ("all", "All")):
            assert f'type="radio" name="ch-status" data-facet="status" value="{key}"' in menu
            assert f'<span class="fbar-menu__opt-text">{label}</span>' in menu
            assert f'data-opt-count="{key}"' in menu
        # The resting option is checked, so the group is never in a "no choice"
        # state the engine would have to invent a meaning for.
        assert 'value="active"\n                   checked' in menu or 'value="active" checked' in menu.replace(
            "\n                   ", " "
        )
        # The attributes are CHECKBOXES, in their own group, under the state.
        assert 'type="checkbox" data-facet="pinned" value="1"' in menu
        assert '<span class="fbar-menu__opt-text">Pinned only</span>' in menu
        assert menu.index('class="ch-viewsel"') < menu.index('class="ch-onlys"')
        # Both groups come FIRST, above the optional refinements.
        assert menu.index('class="ch-onlys"') < menu.index("fbar-menu__foot")
        # No segmented control anywhere on the page any more — not on the bar,
        # not in the menu. Anchored on the bar's aria-label rather than its class
        # list: the class list carries opt-in modifiers (`fbar--ranked`) that
        # this test has no view on.
        bar = html.split('aria-label="Search, filter and sort chats"', 1)[1].split('id="ch-filter-menu"', 1)[0]
        assert "fbar-seg__btn" not in bar
        assert "fbar-seg__btn" not in html and 'data-own="' not in html
        # The bespoke "· Archived" label on the Filter button is gone with them:
        # the chips beside the count say what is applied, and unlike the label
        # they can be clicked off.
        assert 'id="ch-filter-view"' not in html
        assert 'id="ch-chips"' in html
        # Search and sort — and NO view toggle: this page has one projection, so
        # `.fbar-view` is absent from the bar and `view` from the engine config.
        assert 'id="ch-search"' in html
        assert 'id="ch-sort"' in html
        assert "fbar-view" not in html
        assert 'data-view="grid"' not in html and 'data-view="table"' not in html
        assert 'id="ch-grid"' not in html
        # Sorting is the toolbar's <select> — there are no column headers to
        # click, because the list is not a table.
        for order in ("updated_desc", "name_asc", "agent_asc"):
            assert f'value="{order}"' in html
        assert "data-sort-key" not in html
        assert "<table" not in html.split('id="ch-list"', 1)[1], "the list must not be a table"

    def test_multi_select_and_bulk_actions_are_rendered(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="One")
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert 'id="ch-select-all"' in html
        assert 'class="ch-check"' in html
        for action in ("pin", "unpin", "archive", "restore", "delete"):
            assert f'data-bulk="{action}"' in html
        assert 'id="ch-bulk"' in html and "hidden" in html.split('id="ch-bulk"')[1][:40]

    def test_toolbar_is_the_shared_component_with_librarys_placement(self, web_client, admin_cookie, monkeypatch):
        """One toolbar, not a lookalike: the page renders the SHARED component
        /library renders — the same `.fbar`, opted into the same `.fbar--ranked`
        rank treatment (filter_toolbar.css) — in a browsing block at the head of
        its list, and places its two page-level controls the way /library does:
        search at the LEFT end of the controls row, the primary action at the
        RIGHT end, with the narrowing controls between them. The header is the
        page's name and nothing else.

        This asserted the floating `.fbar-dock` until TCRD-280. The dock was
        bought for a real property — controls reachable at row 200 as much as at
        row 1 — but it floats over the FOOT of the page, so it covered the last
        rows on every screen and put the controls below the list they narrow.
        /library left it in #1751 and /chats was the only caller still on it.
        The assertion is INVERTED rather than deleted: the dock must not come
        back to this page by accident, and the two pages must not drift apart
        again."""
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="Something")
        html = web_client.get("/chats", cookies=admin_cookie).text
        assert "fbar-dock" not in html, "the toolbar heads the list; it does not float over its foot"
        assert 'class="ch-browse"' in html
        assert "fbar--ranked" in html, "the shared rank treatment, not a page-local copy of it"
        # Bounded by the state line, which is the next landmark after the row.
        bar = html.split('aria-label="Search, filter and sort chats"', 1)[1].split('class="ch-listhead"', 1)[0]
        assert 'id="ch-search"' in bar, "search rides the toolbar, not the header"
        assert 'class="cc-btn cc-btn--primary ch-new"' in bar, "the primary action closes the row"
        assert bar.index('id="ch-search"') < bar.index('id="ch-filter-btn"') < bar.index("ch-new")
        # The state line is BELOW the controls, against the list it describes —
        # the dock had the chips ABOVE the bar, which was right only while the
        # bar itself sat under the list.
        assert html.index('id="ch-count"') > html.index('id="ch-search"')
        assert html.index('id="ch-chips"') > html.index('id="ch-count"')
        head = html.split('class="ch-head"', 1)[1].split("</div>", 2)[0]
        assert "ch-search" not in head and "ch-new" not in head

    def test_page_rides_the_design_system_shell_and_shared_toolbar(self):
        """No bespoke chrome and no second filter engine: the page extends the
        index shell and loads the SHARED toolbar + row menu, which is what keeps
        it and /library reading as one product."""
        text = (TEMPLATES / "chats.html").read_text(encoding="utf-8")
        assert '{% extends "base_index.html" %}' in text
        assert "css/filter_toolbar.css" in text
        assert "js/filter_toolbar.js" in text
        assert "js/components/chat_row_menu.js" in text
        assert "js/chats_page.js" in text
        # Page CSS is a sheet, not inline in the body (design-system contract).
        assert "css/chats.css" in text
        assert (STATIC / "css" / "chats.css").exists()


# ── Archive / restore / delete ────────────────────────────────────────────


class TestArchiveRestoreDelete:
    def test_archive_is_reversible_and_delete_is_not(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Tidy me", messages=2)
        repo = web_client.app.state.chat_repo

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200 and r.json()["archived"] is True
        assert repo.get_session(sid).archived is True
        # Archived means "put away", not "gone" — it must still be readable, or
        # the Archived view has nothing to show and Restore nothing to restore.
        assert repo.get_session(sid) is not None

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": False}, cookies=admin_cookie)
        assert r.status_code == 200 and r.json()["archived"] is False
        assert repo.get_session(sid).archived is False

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204
        assert repo.get_session(sid) is None, "Delete must mean the row is gone"

    def test_plain_delete_still_only_archives(self, web_client, admin_cookie, monkeypatch):
        """The long-standing `DELETE /sessions/{id}` is unchanged — the chat page
        and the rail row menus both use it, and this page's Archive/Delete split
        was added beside it, not on top of it."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Soft")
        assert web_client.delete(f"/api/chat/sessions/{sid}", cookies=admin_cookie).status_code == 204
        row = web_client.app.state.chat_repo.get_session(sid)
        assert row is not None and row.archived is True

    def test_both_endpoints_are_ownership_gated_with_404(self, web_client, admin_cookie, monkeypatch):
        """404, never 403: a 403 would confirm that somebody else's session id
        exists, which is a probe."""
        _enable_chat(web_client, monkeypatch)
        other = _seed(web_client, title="Not yours", email="someone@else.com")
        assert (
            web_client.put(
                f"/api/chat/sessions/{other}/archived", json={"archived": True}, cookies=admin_cookie
            ).status_code
            == 404
        )
        assert web_client.delete(f"/api/chat/sessions/{other}/permanent", cookies=admin_cookie).status_code == 404
        assert web_client.app.state.chat_repo.get_session(other) is not None
        # And an id that never existed reads the same way.
        assert web_client.delete("/api/chat/sessions/chat_nope/permanent", cookies=admin_cookie).status_code == 404

    def test_hard_delete_takes_the_messages_with_it(self, web_client, admin_cookie, monkeypatch):
        """DuckDB has no ON DELETE CASCADE, so the children have to be deleted
        explicitly — a session with messages is exactly the case that would
        otherwise fail on the FK."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Chatty", messages=6)
        repo = web_client.app.state.chat_repo
        assert len(repo.list_messages(sid)) == 6
        assert web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie).status_code == 204
        assert repo.get_session(sid) is None
        assert repo.list_messages(sid) == []

    def test_require_archived_refuses_a_live_conversation(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529: `agnes chat sessions delete --permanent` enforces
        "archived only", and a client-side check races an unarchive from
        another client. With `require_archived=true` the server re-reads the
        row and refuses a LIVE one with a typed 409 — nothing is deleted."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Still live", messages=2)
        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent?require_archived=true", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "not_archived"
        assert web_client.app.state.chat_repo.get_session(sid) is not None

    def test_require_archived_allows_an_archived_conversation(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Archived then gone")
        assert (
            web_client.put(
                f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie
            ).status_code
            == 200
        )
        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent?require_archived=true", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert web_client.app.state.chat_repo.get_session(sid) is None

    def test_the_web_page_may_still_delete_a_live_conversation(self, web_client, admin_cookie, monkeypatch):
        """The precondition is opt-in: `/chats`'s own Delete (chats_page.js::
        destroy, behind its danger confirmation) deliberately works on live
        rows and must keep working."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Live delete")
        assert web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie).status_code == 204
        assert web_client.app.state.chat_repo.get_session(sid) is None

    def test_a_restore_during_teardown_cannot_be_deleted_through(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 10: `require_archived` checked the flag, then
        awaited the sandbox teardown, then deleted — so a restore landing in
        that gap erased a LIVE conversation. The condition now rides the
        DELETE itself, and the route answers 409."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Restored mid-flight", messages=2)
        repo = web_client.app.state.chat_repo
        repo.archive_session(sid)

        import app.api.chat as chat_api

        async def _restore_during_teardown(request, chat_id, *, reason, confirm=False):
            # The interleaving, made deterministic: another client restores
            # the conversation while this request is inside the teardown.
            repo.restore_session(chat_id)
            return True, ""

        monkeypatch.setattr(chat_api, "_kill_quietly", _restore_during_teardown)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent?require_archived=true", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "not_archived"
        assert repo.get_session(sid) is not None, "a conversation restored mid-flight must survive"

    def test_a_failed_teardown_keeps_the_row_and_says_so(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 10: the session row is the only handle an
        operator has on a sandbox that is still running, so a teardown that
        failed must not be followed by deleting it — the caller gets a typed,
        retryable refusal instead of an orphan nobody can find."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Stuck sandbox")
        repo = web_client.app.state.chat_repo

        import app.api.chat as chat_api

        async def _teardown_fails(request, chat_id, *, reason, confirm=False):
            return False, "kill_failed"

        monkeypatch.setattr(chat_api, "_kill_quietly", _teardown_fails)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert repo.get_session(sid) is not None, "the row must survive so the sandbox stays discoverable"

    def test_kill_quietly_reports_failure_without_raising(self, web_client, monkeypatch):
        """Archive keeps ignoring the answer (its row survives either way);
        only permanent delete acts on it. The helper itself must still never
        raise."""
        import asyncio
        from types import SimpleNamespace

        import app.api.chat as chat_api

        class _Boom:
            async def kill(self, chat_id, *, reason):
                raise RuntimeError("runner unreachable")

        class _Fine:
            async def kill(self, chat_id, *, reason):
                return None

        def _req(mgr):
            return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_manager=mgr)))

        assert asyncio.run(chat_api._kill_quietly(_req(None), "c1", reason="t"))[0] is True
        assert asyncio.run(chat_api._kill_quietly(_req(_Fine()), "c1", reason="t"))[0] is True
        assert asyncio.run(chat_api._kill_quietly(_req(_Boom()), "c1", reason="t")) == (False, "kill_failed")

    def test_archive_refuses_when_the_teardown_failed(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 19 REVERSES round 15's fire-and-forget archive.

        The old reasoning was "the row survives, so a sandbox left behind is
        still reachable through it" — but archiving is exactly what takes the
        row out of normal history, so a surviving runner ends up attached to
        something nobody looks at. A failed teardown now refuses the archive
        and the conversation stays live (visible)."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Archive me anyway")

        import app.api.chat as chat_api

        async def _teardown_fails(request, chat_id, *, reason, confirm=False):
            assert confirm is True, "archive must ask for confirmation now"
            return False, "kill_failed"

        monkeypatch.setattr(chat_api, "_kill_quietly", _teardown_fails)
        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 409, r.text
        body = r.json()["detail"]
        assert body["error"] == "teardown_failed" and body["reason"] == "kill_failed"
        assert web_client.app.state.chat_repo.get_session(sid).archived is False

    def test_the_legacy_soft_delete_refuses_on_a_failed_teardown_too(self, web_client, admin_cookie, monkeypatch):
        """`DELETE /sessions/{id}` archives as well, so it carries the same
        rule — and now reaches a remote owner instead of 503-ing on a replica
        that simply does not host the conversation."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Soft delete me")

        import app.api.chat as chat_api

        async def _teardown_fails(request, chat_id, *, reason, confirm=False):
            return False, "remote_teardown_unconfirmed"

        monkeypatch.setattr(chat_api, "_kill_quietly", _teardown_fails)
        r = web_client.delete(f"/api/chat/sessions/{sid}", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert web_client.app.state.chat_repo.get_session(sid).archived is False

    def test_the_delete_holds_the_lifecycle_lock_across_its_whole_sequence(self, web_client):
        """Devin #2529 round 11, the mechanism itself.

        DuckDB cannot remove the children and the parent in one transaction
        (its FK check does not see same-transaction child deletes), so the
        conditional delete is three statements — and a restore landing
        between them kept the conversation but lost its transcript. The
        backend is single-process by construction, so one process-wide lock
        over archive/restore/delete IS every writer there is.

        Pinned by OBSERVING the lock rather than by hoping a thread
        interleaves: while the delete runs, no other thread can take it.
        """
        import threading

        from app.chat.persistence import _SESSION_LIFECYCLE_LOCK

        sid = _seed(web_client, title="Locked while deleting", messages=2)
        repo = web_client.app.state.chat_repo
        repo.archive_session(sid)

        free_during_delete: list[bool] = []
        real_conn = repo._conn

        class _ProbingConn:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def execute(self, sql, params=None):
                out = self._inner.execute(sql, params) if params is not None else self._inner.execute(sql)
                if "DELETE FROM chat_messages" in str(sql):

                    def _try_take() -> None:
                        got = _SESSION_LIFECYCLE_LOCK.acquire(blocking=False)
                        free_during_delete.append(got)
                        if got:
                            _SESSION_LIFECYCLE_LOCK.release()

                    # Another THREAD: the lock is re-entrant for its owner,
                    # so asking from this one would always succeed.
                    t = threading.Thread(target=_try_take)
                    t.start()
                    t.join(timeout=5)
                return out

        repo._conn = _ProbingConn(real_conn)
        try:
            assert repo.hard_delete_session(sid, require_archived=True) is True
        finally:
            repo._conn = real_conn

        assert free_during_delete == [False], "archive/restore must be locked out for the whole delete sequence"

    def test_an_api_role_forwards_the_teardown_to_the_owning_gateway(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 15: on an API-only role there is no local
        `chat_manager` — the sandboxes live in the gateway process — and the
        delete read that missing manager as "nothing to stop", removing the
        only row pointing at a sandbox the gateway still owned.

        The teardown is forwarded over the same coordination path
        `ChatManager.kill` uses from a non-owning replica, and the owner
        releasing the routing lease is the confirmation."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Owned elsewhere")
        repo = web_client.app.state.chat_repo
        repo.archive_session(sid)
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)

        published: list[tuple[str, str]] = []

        async def _publish(chat_id, command, *, reason=None, extra=None):
            published.append((chat_id, command))
            # The owner tears the sandbox down and acknowledges it, echoing
            # the requester's own operation id.
            inbound.publish_kill_ack(chat_id, (extra or {}).get("op_id", ""), ok=True)
            return 1

        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent?require_archived=true", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert published == [(sid, "kill")], "the teardown must reach the owning gateway"
        assert repo.get_session(sid) is None

    def test_an_api_role_refuses_the_delete_when_the_owner_never_answers(self, web_client, admin_cookie, monkeypatch):
        """The other half: forwarded, but the owner still holds the lease
        when the bounded wait expires — the row stays, so the sandbox stays
        discoverable, and the caller gets the typed retryable refusal."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Owner asleep")
        repo = web_client.app.state.chat_repo
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)

        async def _publish(chat_id, command, *, reason=None, extra=None):
            return 1  # forwarded, but the owner never acknowledges

        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 0.3)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_POLL_SECONDS", 0.05)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert repo.get_session(sid) is not None, "the row must survive so the sandbox stays discoverable"

    def test_an_api_role_refuses_the_delete_when_the_forward_cannot_be_published(
        self, web_client, admin_cookie, monkeypatch
    ):
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="No coordination")
        repo = web_client.app.state.chat_repo
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)

        async def _boom(chat_id, command, *, reason=None, extra=None):
            raise inbound.InboundPublishFailed("coordination unavailable")

        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _boom)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert repo.get_session(sid) is not None
        assert chat_api is not None  # (import kept meaningful for the reader)

    def test_an_unowned_conversation_deletes_on_an_api_role(self, web_client, admin_cookie, monkeypatch):
        """No lease means no gateway is holding this conversation — which is
        also what a single-process deployment looks like — so there is
        nothing to confirm and the delete proceeds."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Nobody owns me")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert web_client.app.state.chat_repo.get_session(sid) is None

    def test_archive_waits_for_the_owners_acknowledgement(self, web_client, admin_cookie, monkeypatch):
        """Round 19: archive uses the SAME confirmation the permanent delete
        does — the owner acks the teardown, and only then does the
        conversation leave the history."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Archive from the api role")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)

        published: list[str] = []

        async def _publish(chat_id, command, *, reason=None, extra=None):
            published.append(command)
            inbound.publish_kill_ack(chat_id, (extra or {}).get("op_id", ""), ok=True)
            return 1

        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200, r.text
        assert published == ["kill"]
        assert web_client.app.state.chat_repo.get_session(sid).archived is True

    def test_archive_refuses_when_the_owner_acks_a_failure(self, web_client, admin_cookie, monkeypatch):
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Owner could not stop it")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)

        async def _publish(chat_id, command, *, reason=None, extra=None):
            inbound.publish_kill_ack(
                chat_id, (extra or {}).get("op_id", ""), ok=False, reason="RuntimeError: docker daemon unreachable"
            )
            return 1

        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["reason"] == "remote_teardown_unconfirmed"
        assert web_client.app.state.chat_repo.get_session(sid).archived is False

    def test_restoring_is_never_blocked_by_a_teardown(self, web_client, admin_cookie, monkeypatch):
        """Un-archiving tears nothing down — it must not be refused for a
        sandbox that could not be stopped."""
        import app.api.chat as chat_api

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Bring me back")
        repo = web_client.app.state.chat_repo
        repo.archive_session(sid)

        async def _teardown_fails(request, chat_id, *, reason, confirm=False):
            raise AssertionError("restore must not attempt a teardown")

        monkeypatch.setattr(chat_api, "_kill_quietly", _teardown_fails)
        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": False}, cookies=admin_cookie)
        assert r.status_code == 200, r.text
        assert repo.get_session(sid).archived is False

    def test_a_remote_owner_is_confirmed_even_when_a_local_manager_exists(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 16: with a manager present but ANOTHER gateway
        owning the session, `ChatManager.kill` forwards and swallows a failed
        forward — its return says nothing about the remote sandbox. The
        delete used to trust it and remove the row anyway.

        Ownership decides the path now: a session owned elsewhere goes
        through the same confirm helper, manager or no manager."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Owned by gateway-2")
        repo = web_client.app.state.chat_repo

        killed: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                killed.append(chat_id)

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(
            routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True)
        )  # never released
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        async def _publish(chat_id, command, *, reason=None, extra=None):
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 0.3)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_POLL_SECONDS", 0.05)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert repo.get_session(sid) is not None, "the row must survive an unconfirmed remote teardown"
        assert killed == [], "a remotely owned session is not torn down through the local manager"

    def test_a_remote_owner_that_releases_lets_the_delete_through(self, web_client, admin_cookie, monkeypatch):
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Gateway-2 answers")
        repo = web_client.app.state.chat_repo

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                raise AssertionError("a remotely owned session must not be killed locally")

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        async def _publish(chat_id, command, *, reason=None, extra=None):
            # Torn down, and says so — under the requester's own op id.
            inbound.publish_kill_ack(chat_id, (extra or {}).get("op_id", ""), ok=True)
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert repo.get_session(sid) is None

    def test_a_locally_owned_session_still_uses_the_local_manager(self, web_client, admin_cookie, monkeypatch):
        """Unchanged for the case that is not split: this gateway holds the
        lease, so its own kill is the answer — no forwarding, no waiting."""
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Mine")
        repo = web_client.app.state.chat_repo

        killed: list[str] = []
        published: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                killed.append(chat_id)

        async def _publish(chat_id, command, *, reason=None, extra=None):
            published.append(command)
            return 1

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-1", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(inbound, "publish_control", _publish)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert killed == [sid]
        assert published == [], "a locally owned session needs no forwarding"
        assert repo.get_session(sid) is None

    def test_an_owner_that_reports_a_failed_teardown_blocks_the_delete(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 17: the routing lease is released at the START
        of the owner's kill — before the sandbox is destroyed — so it could
        never prove the teardown finished. The owner now ACKNOWLEDGES the
        result, and a failure ack keeps the conversation."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Teardown blew up")
        repo = web_client.app.state.chat_repo
        owners = {sid: "gateway-2"}
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(owners.get(chat_id), True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        async def _publish(chat_id, command, *, reason=None, extra=None):
            # Exactly what the owner does: it releases the routing lease at
            # the START of its kill — which is why the lease cannot be the
            # confirmation — and only afterwards finds out the sandbox could
            # not be destroyed.
            owners.pop(chat_id, None)
            inbound.publish_kill_ack(chat_id, ok=False, reason="RuntimeError: docker daemon unreachable")
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "teardown_failed"
        assert repo.get_session(sid) is not None

    def test_a_stale_ack_from_an_earlier_kill_is_not_mistaken_for_this_one(self, web_client, admin_cookie, monkeypatch):
        """The requester clears the previous result before asking, so what it
        waits for can only answer its own command."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Stale ack")
        repo = web_client.app.state.chat_repo
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        # An earlier, successful teardown left its answer behind — under its
        # own operation id, which is why it cannot answer this request.
        inbound.publish_kill_ack(sid, "an-earlier-operation", ok=True)

        async def _publish(chat_id, command, *, reason=None, extra=None):
            return 1  # this owner never answers

        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 0.3)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_POLL_SECONDS", 0.05)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert repo.get_session(sid) is not None

    def test_a_coordination_outage_blocks_the_delete(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 18: `owner_of` answers `None` both for "nobody
        holds the lease" and for "the backend could not be reached", so an
        outage used to read as unowned and the delete removed the only row
        tracking a sandbox that may still be running elsewhere."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Redis is down")
        repo = web_client.app.state.chat_repo
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        # Coordination IS configured (this is a role-split deployment)...
        monkeypatch.setattr("app.coordination.factory.resolve_backend_name", lambda: "redis")
        # ...and cannot answer.
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, False))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        body = r.json()["detail"]
        assert body["error"] == "teardown_failed"
        assert body["reason"] == "coordination_unavailable"
        assert repo.get_session(sid) is not None, "the row must survive an unknown ownership"

    def test_no_lease_with_coordination_configured_still_deletes(self, web_client, admin_cookie, monkeypatch):
        """ "Nobody holds it" is a real answer when the backend gave it."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Nobody holds it")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr("app.coordination.factory.resolve_backend_name", lambda: "redis")
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert web_client.app.state.chat_repo.get_session(sid) is None

    def test_a_deployment_without_coordination_takes_the_local_path(self, web_client, admin_cookie, monkeypatch):
        """The single-process shape is read from CONFIG, never from a failed
        call: there is no other process, so there is nothing to confirm."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Single process")
        killed: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                killed.append(chat_id)

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr("app.coordination.factory.resolve_backend_name", lambda: "memory")
        # Even an unavailable answer is harmless here — nothing else exists.
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, False))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert killed == [sid]
        assert web_client.app.state.chat_repo.get_session(sid) is None

    def test_archive_refuses_during_a_coordination_outage(self, web_client, admin_cookie, monkeypatch):
        """Round 19: unknown ownership is unknown for archive too. Hiding a
        conversation whose sandbox may be running elsewhere is the thing
        this rule exists to prevent, so the archive is refused and the
        conversation stays visible."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Archive during an outage")
        killed: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                killed.append(chat_id)

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr("app.coordination.factory.resolve_backend_name", lambda: "redis")
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, False))

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["reason"] == "coordination_unavailable"
        assert killed == [], "ownership is unknown, so nothing is torn down on a guess"
        assert web_client.app.state.chat_repo.get_session(sid).archived is False

    def test_archive_takes_the_local_path_without_coordination(self, web_client, admin_cookie, monkeypatch):
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Single-process archive")
        killed: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                killed.append(chat_id)

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr("app.coordination.factory.resolve_backend_name", lambda: "memory")
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, False))

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200, r.text
        assert killed == [sid]
        assert web_client.app.state.chat_repo.get_session(sid).archived is True

    def test_two_concurrent_requesters_do_not_read_each_others_ack(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 20: the ack used to be keyed per CONVERSATION,
        so an archive and a delete racing on one conversation could each
        accept the other's answer. Each request now waits on its own
        operation id."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Two requests, one conversation")
        repo = web_client.app.state.chat_repo
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 0.3)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_POLL_SECONDS", 0.05)

        seen_ops: list[str] = []

        async def _publish(chat_id, command, *, reason=None, extra=None):
            op_id = (extra or {}).get("op_id", "")
            seen_ops.append(op_id)
            # ANOTHER request's successful teardown is sitting in
            # coordination; this one is never answered.
            inbound.publish_kill_ack(chat_id, "somebody-elses-operation", ok=True)
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["reason"] == "remote_teardown_unconfirmed"
        assert repo.get_session(sid) is not None
        assert seen_ops and seen_ops[0] not in ("", "somebody-elses-operation")

    def test_each_request_mints_its_own_operation_id(self, web_client, admin_cookie, monkeypatch):
        """Two sequential deletes must not reuse one slot — the second would
        otherwise be answered by the first's leftover result."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        first = _seed(web_client, title="First")
        second = _seed(web_client, title="Second")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        ops: list[str] = []

        async def _publish(chat_id, command, *, reason=None, extra=None):
            op_id = (extra or {}).get("op_id", "")
            ops.append(op_id)
            inbound.publish_kill_ack(chat_id, op_id, ok=True)
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)

        for sid in (first, second):
            assert web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie).status_code == 204
        assert len(ops) == 2 and ops[0] != ops[1], f"operation ids must be unique per request: {ops}"

    def test_the_ack_slot_is_cleaned_up_after_the_wait(self, web_client, admin_cookie, monkeypatch):
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Tidy up")
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        ops: list[str] = []

        async def _publish(chat_id, command, *, reason=None, extra=None):
            op_id = (extra or {}).get("op_id", "")
            ops.append(op_id)
            inbound.publish_kill_ack(chat_id, op_id, ok=True)
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)
        assert web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie).status_code == 204
        assert inbound.read_kill_ack(sid, ops[0]) is None, "the request's slot must not outlive it"

    def test_a_paused_sandbox_is_destroyed_before_the_row_goes(self, web_client, admin_cookie, monkeypatch):
        """Devin #2529 round 20: a PAUSED sandbox holds no routing lease but
        still holds its allocation, recorded on the row — and the paused-TTL
        sweep that would reclaim it walks rows. Deleting the row without
        checking loses the allocation for good."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Paused but allocated")
        repo = web_client.app.state.chat_repo
        repo.set_sandbox_ref(sid, sandbox_id="sbx-1", runner_pid=4242)

        released: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                pass

            async def release_allocated_sandbox(self, chat_id):
                released.append(chat_id)
                repo.clear_sandbox_ref(chat_id)
                return True

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert released == [sid]
        assert repo.get_session(sid) is None

    def test_a_paused_sandbox_with_no_one_to_destroy_it_refuses(self, web_client, admin_cookie, monkeypatch):
        """API role: no lease to forward to and no provider here — nothing
        addresses that sandbox, so the conversation stays."""
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Paused, unreachable")
        repo = web_client.app.state.chat_repo
        repo.set_sandbox_ref(sid, sandbox_id="sbx-2", runner_pid=4243)
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["reason"] == "sandbox_owner_unknown"
        assert repo.get_session(sid) is not None

    def test_a_sandbox_that_will_not_die_refuses(self, web_client, admin_cookie, monkeypatch):
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Stuck allocation")
        repo = web_client.app.state.chat_repo
        repo.set_sandbox_ref(sid, sandbox_id="sbx-3", runner_pid=4244)

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                pass

            async def release_allocated_sandbox(self, chat_id):
                return False  # the provider would not let go

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["reason"] == "sandbox_teardown_failed"
        assert repo.get_session(sid) is not None

    def test_a_conversation_with_no_sandbox_takes_the_local_path(self, web_client, admin_cookie, monkeypatch):
        from app.chat import routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Nothing allocated")
        repo = web_client.app.state.chat_repo
        assert repo.get_session(sid).sandbox_id is None

        released: list[str] = []

        class _LocalManager:
            async def kill(self, chat_id, *, reason):
                pass

            async def release_allocated_sandbox(self, chat_id):
                released.append(chat_id)
                return True

        monkeypatch.setattr(web_client.app.state, "chat_manager", _LocalManager(), raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState(None, True))

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert released == [], "nothing allocated, nothing to release"
        assert repo.get_session(sid) is None

    def test_a_paused_sandbox_whose_owner_holds_the_lease_is_forwarded(self, web_client, admin_cookie, monkeypatch):
        """With a lease, the owner is known — the allocation is its business
        and the ordinary forwarded teardown applies."""
        import app.api.chat as chat_api
        from app.chat import inbound, routing

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Paused with an owner")
        repo = web_client.app.state.chat_repo
        repo.set_sandbox_ref(sid, sandbox_id="sbx-4", runner_pid=4245)
        monkeypatch.setattr(web_client.app.state, "chat_manager", None, raising=False)
        monkeypatch.setattr(routing, "owner_state", lambda chat_id: routing.OwnerState("gateway-2", True))
        monkeypatch.setattr(routing, "this_gateway_id", lambda: "gateway-1")

        async def _publish(chat_id, command, *, reason=None, extra=None):
            inbound.publish_kill_ack(chat_id, (extra or {}).get("op_id", ""), ok=True)
            return 1

        monkeypatch.setattr(inbound, "publish_control", _publish)
        monkeypatch.setattr(chat_api, "_FORWARDED_KILL_CONFIRM_SECONDS", 2.0)

        r = web_client.delete(f"/api/chat/sessions/{sid}/permanent", cookies=admin_cookie)
        assert r.status_code == 204, r.text
        assert repo.get_session(sid) is None

    def test_repo_restore_and_hard_delete_are_idempotent_and_honest(self, web_client, monkeypatch):
        repo = web_client.app.state.chat_repo
        sid = _seed(web_client, title="Round trip")
        repo.restore_session(sid)  # restoring a live session is a no-op
        assert repo.get_session(sid).archived is False
        repo.archive_session(sid)
        repo.restore_session(sid)
        assert repo.get_session(sid).archived is False
        assert repo.hard_delete_session(sid) is True
        # Returns whether there was anything to delete, so a caller can tell a
        # successful delete from a missing row.
        assert repo.hard_delete_session(sid) is False


class TestMutationResponsesAreTyped:
    def test_pin_response_matches_the_model(self, web_client, admin_cookie, monkeypatch):
        from app.api.chat import SessionPinnedResponse

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Pin me")
        r = web_client.put(f"/api/chat/sessions/{sid}/pin", json={"pinned": True}, cookies=admin_cookie)
        assert r.status_code == 200
        old_untyped = {"id": sid, "pinned": True}
        assert r.json() == old_untyped
        assert SessionPinnedResponse.model_validate(r.json()).model_dump() == old_untyped

    def test_rename_response_matches_the_model(self, web_client, admin_cookie, monkeypatch):
        from app.api.chat import SessionRenamedResponse

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Before")
        r = web_client.put(f"/api/chat/sessions/{sid}/title", json={"title": "After"}, cookies=admin_cookie)
        assert r.status_code == 200
        old_untyped = {"id": sid, "title": "After"}
        assert r.json() == old_untyped
        assert SessionRenamedResponse.model_validate(r.json()).model_dump() == old_untyped

    def test_archived_response_matches_the_model(self, web_client, admin_cookie, monkeypatch):
        from app.api.chat import SessionArchivedResponse

        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Archive me")
        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200
        old_untyped = {"id": sid, "archived": True}
        assert r.json() == old_untyped
        assert SessionArchivedResponse.model_validate(r.json()).model_dump() == old_untyped


# ── The page's own client-side contract ───────────────────────────────────


class TestChatsPageScript:
    def test_actions_use_the_existing_per_session_endpoints(self):
        js = PAGE_JS.read_text(encoding="utf-8")
        for path in ("/pin", "/title", "/archived", "/permanent"):
            assert path in js, f"chats_page.js must call {path}"
        assert "promptModal" in js, "rename must use the app-wide modal"
        assert "confirmModal" in js and "danger: true" in js, "delete must be confirmed, destructively"
        # Archive is reversible, so it is deliberately NOT confirmed — only the
        # delete path may reach confirmDelete.
        assert js.count("confirmDelete(") >= 2

    def test_rows_update_in_place_rather_than_reloading(self):
        """A reload would throw away the search term, segment and sort the caller
        set up to find these rows — on a tidy-up surface that is most of the work
        they had done."""
        js = PAGE_JS.read_text(encoding="utf-8")
        assert "location.reload" not in js
        assert "toolbar.refresh()" in js
        # The bucket set is DERIVED from the row's state flags, so the client and
        # the server cannot disagree about which view a row belongs to.
        assert "function syncBuckets" in js

    def test_selection_cannot_survive_a_filter_invisibly(self):
        """A bulk action must never reach a row the caller can no longer see."""
        js = PAGE_JS.read_text(encoding="utf-8")
        assert "syncSelection();" in js.split("onApply:", 1)[1], "the engine's apply hook must re-sync it"
        assert "r.hidden" in js

    def test_shared_with_me_rows_offer_no_owner_actions(self):
        """Pin / rename / archive / delete are owner-only server-side (404), so a
        co-drive conversation someone else owns must show none of them — and no
        checkbox, or a bulk action would silently skip it."""
        text = (TEMPLATES / "chats.html").read_text(encoding="utf-8")
        assert "{% if c.owned %}" in text
        assert "Shared with you" in text
        js = PAGE_JS.read_text(encoding="utf-8")
        assert 'dataset.owned === "1"' in js

    def test_every_mutation_refreshes_the_rail(self):
        """The rail sits BESIDE this page and lists the same conversations, so
        anything that moves here has to move there. It did not: an archived
        conversation went on sitting in the rail's Pinned shelf, and a rename or
        a delete was just as stale, until the next full page load — because
        `rail_history.js`'s `load()` was module-private and nothing on the page
        could reach it.

        The refresh rides `afterMutation`, the single funnel every action on this
        page already goes through (archive, restore, pin, unpin, rename, delete,
        and every bulk equivalent), rather than being bolted onto each one."""
        page = PAGE_JS.read_text(encoding="utf-8")
        fn = page[page.index("function afterMutation(source)") : page.index("// ---- Feedback for one row's action")]
        assert "window.railChatHistory.reload()" in fn
        assert "if (source !== FROM_RAIL && window.railChatHistory && window.railChatHistory.reload)" in fn

        rail = RAIL_JS.read_text(encoding="utf-8")
        assert "window.railChatHistory = Object.assign(" in rail, "merged, so railChatSections survives"
        assert "{ reload: load }" in rail

    def test_archiving_offers_an_undo_and_restoring_does_not(self):
        """Archive is the one row action whose result LEAVES THE VIEW while
        being reversible, so it is the one that earns a toast: without it the row
        simply vanished, and undoing a click meant opening Filter, choosing
        Archived, finding the row and hitting Restore.

        Restore gets none — it happens while the caller is deliberately looking
        AT the archive, having gone there to do exactly this, so the row leaving
        is the confirmation and an Undo would only offer to re-archive it.

        It rides the shared `showUndoToast` every admin delete already uses, so
        the app keeps ONE undo affordance."""
        page = PAGE_JS.read_text(encoding="utf-8")
        assert "function announceUndo" in page
        assert "window.showUndoToast" in page
        # Absent helper → no toast, never a broken action.
        assert 'if (typeof window.showUndoToast !== "function") return;' in page

        archive = page[page.index("onArchive: function ()") : page.index("onRestore: function ()")]
        assert "announceUndo(" in archive
        restore = page[page.index("onRestore: function ()") : page.index("onDelete: function ()")]
        assert "announceUndo(" not in restore

        # The bulk equivalent announces ONCE for the batch, and only on a clean
        # run — an Undo over a half-failed batch would promise to put back rows
        # that never moved.
        assert "function runBulk(label, targets, action, onAllDone)" in page
        assert "if (onAllDone) onAllDone();" in page
        bulk = page[page.index('} else if (kind === "archive")') : page.index('} else if (kind === "restore")')]
        assert "announceUndo(" in bulk
        assert "Promise.all(going.map(" in bulk, "undo puts back exactly the rows this action moved"

    def test_the_shared_undo_toast_accepts_a_callback(self):
        """/chats un-archives with `PUT .../archived {archived:false}`, which the
        helper's POST-to-a-URL form cannot express. The two forms report failure
        differently and must not be conflated: a URL is judged on `response.ok`,
        a callback on whether its promise settles. Reading `.ok` off a callback's
        result would break the common case, since the app's own `api()` throws on
        non-2xx and resolves with parsed JSON that has no `ok` at all."""
        html = (TEMPLATES / "_app_scripts.html").read_text(encoding="utf-8")
        toast = html[html.index("window.showUndoToast = function") :]
        assert "if (typeof restoreUrl === 'function') {" in toast
        assert "await restoreUrl();   // rejects on failure; nothing to inspect" in toast
        # The URL form keeps its own check.
        assert "if (!r.ok) {" in toast

    def test_bulk_failure_does_not_lose_the_rest(self):
        """One failure among ten must not abort the other nine — allSettled
        semantics, not a Promise.all that rejects on the first error."""
        js = PAGE_JS.read_text(encoding="utf-8")
        assert "function runBulk" in js
        assert ".catch(function () {" in js

    def test_row_menu_reads_its_row_at_open_time(self):
        """The page updates rows in place, so a `session` snapshot taken when the
        menu was built would offer "Pin" on a row it had just pinned."""
        menu = MENU_JS.read_text(encoding="utf-8")
        assert "function buildActions" in menu
        # Built inside the click handler (the optional heading rides after it).
        assert "open(btn, buildActions()" in menu
        # Archive and Restore are one wiring, chosen from the row's own state.
        assert "s.archived && opts.onRestore" in menu
        assert "!s.archived && opts.onArchive" in menu

    def test_no_pin_control_anywhere_on_an_archived_row(self):
        """Pinned and archived are contradictory states, so neither control
        offers either direction on an archived row.

        A pin means "keep this at the top of my list"; archiving means "this is
        not in my list". The state is therefore prevented at the source —
        `archive_session` clears `pinned_at`, the pin endpoint refuses a pin on
        an archived row, and `_chats_rows` never presents one as pinned — which
        is why there is no Unpin branch to keep here either: an archived row
        never carries `data-pinned` for a control to act on."""
        menu = MENU_JS.read_text(encoding="utf-8")
        assert "if (!s.archived) {" in menu
        assert '{ id: "pin", label: s.pinned ? "Unpin" : "Pin"' in menu
        page = PAGE_JS.read_text(encoding="utf-8")
        # The bulk bar's availability check AND its action, both gated.
        assert page.count('r.dataset.pinned !== "1" && r.dataset.archived !== "1"') == 2
        # Archiving in place drops the pin too, or the row keeps a glyph and a
        # `data-pinned` that a reload would not reproduce.
        assert 'if (archived && row.dataset.pinned === "1") setRowPinned(row, false);' in page

    def test_menu_offers_archive_only_where_a_caller_supplies_it(self):
        """Delete in the shared menu means PERMANENT delete, so the component
        offers it only to a caller that passes a real delete handler. The rail
        and the chat page's action is the soft-archive `DELETE /sessions/{id}`,
        so they wire it as Archive and pass no `onDelete`: a "Delete" item on
        them was a destructive label on a reversible action."""
        menu = MENU_JS.read_text(encoding="utf-8")
        assert "if (opts.onDelete) {" in menu, "Delete must be offered only where a caller wires it"
        for path in (RAIL_JS, CHAT_JS):
            js = path.read_text(encoding="utf-8")
            assert "onArchive: () => archiveSession(" in js, f"{path.name} must offer its soft delete as Archive"
            assert "onDelete" not in js, f"{path.name} has no permanent delete to offer"

    @staticmethod
    def _body(js: str, signature: str) -> str:
        """The source of one function, from its signature to the next function
        at the same (or lower) indentation — enough to see the confirmation
        copy and the request it guards side by side."""
        start = js.index(signature)
        line = js[js.rindex("\n", 0, start) + 1 : start]
        indent = line[: len(line) - len(line.lstrip())]
        end = js.find("\n" + indent + "}\n", start)
        assert end > start, f"could not find the end of {signature!r}"
        return js[start:end]

    def test_confirmation_copy_matches_the_route_it_guards(self):
        """Each "are you sure" dialog must promise what its request does.

        The rail and chat-page menus used to say `"<name>" will be permanently
        deleted.` over `DELETE /api/chat/sessions/{id}` — which archives. Pin
        each dialog to its route: the soft route's copy says Archive and names
        where to restore it; only copy guarding `/permanent` may say
        "permanently deleted"."""
        for path in (RAIL_JS, CHAT_JS):
            body = self._body(path.read_text(encoding="utf-8"), "function archiveSession(")
            assert "/api/chat/sessions/${" in body and '{ method: "DELETE" }' in body
            assert "/permanent" not in body, f"{path.name}: archive must call the soft route"
            assert 'title: "Archive conversation?"' in body
            assert 'confirmText: "Archive"' in body
            assert "danger: false" in body, f"{path.name}: a reversible action must not look destructive"
            assert "Chats → Archived" in body, f"{path.name}: the copy must say where to restore it"
            assert "permanent" not in body.lower().replace("/permanent", ""), (
                f"{path.name}: archive copy must not promise a permanent delete"
            )
        page = PAGE_JS.read_text(encoding="utf-8")
        destroy = self._body(page, "function destroy(")
        assert '"/permanent"' in destroy, "/chats Delete must call the hard-delete route"
        confirm = self._body(page, "function confirmDelete(")
        assert "will be permanently deleted" in confirm
        assert "Archive it instead" in confirm, "/chats Delete copy must offer Archive as the alternative"
        # And the /chats row menu's Delete runs exactly that pair.
        on_delete = page[page.index("onDelete: function ()") :]
        on_delete = on_delete[: on_delete.index("});")]
        assert "confirmDelete(1" in on_delete and "destroy(row)" in on_delete

    def test_segments_multi_is_documented_in_the_shared_engine(self):
        """The non-exclusive segment mode is a shared-engine feature, not a
        page-local fork of the filter code."""
        js = TOOLBAR_JS.read_text(encoding="utf-8")
        assert "segMulti" in js
        assert "multi: true" in js
        # `all` stops being a wildcard in that mode — the whole reason archived
        # rows can be excluded from the default view.
        assert "segValue === 'all' && !segMulti" in js


# ── Nothing in the list may be unreachable ────────────────────────────────
#
# The default view excludes archived conversations, so the count read "7 of 27
# chats" with no control anywhere near it and a search for a hidden chat's own
# title returned nothing: twenty conversations that were put away looked
# exactly like twenty that were lost (#1974).


class TestNothingIsUnreachable:
    def test_search_looks_past_the_show_filter_not_just_inside_it(self):
        """A search is a request for one named thing. A filter that hides it makes
        the thing unfindable, not merely unlisted — so on /chats the search
        outranks the Show filter. Per-FACET and opt-in (`spansSearch`), which is
        why it does not leak to Agent or Source: those the reader set on purpose.

        This rode `segments.searchSpansSegments` until the four views became a
        facet; the option went with them, since /library's tabs — the one
        remaining `segments` caller — are a real scope and mean it. The
        behaviour is executed, not just grepped, in
        tests/test_web_chats_filter_clear.py."""
        js = TOOLBAR_JS.read_text(encoding="utf-8")
        assert "searchSpansSegments" not in js and "segSpansOnSearch" not in js
        facet = js[js.index("function facetMatch(row)") : js.index("function has(allowed, value)")]
        assert "if (f.spansSearch && searchActive()) continue;" in facet
        # It has to come BEFORE the facet's own test, or it never runs.
        assert facet.index("f.spansSearch") < facet.index("f.whenEmpty")

        page = PAGE_JS.read_text(encoding="utf-8")
        assert "spansSearch: true" in page, "/chats' state facet is what opts in"
        assert page.index('key: "status"') < page.index("spansSearch: true")
        # NOT on the attribute toggles or the categories — those the reader set.
        assert page.index("spansSearch: true") < page.index('key: "pinned"')

    def test_the_count_has_a_control_behind_it(self):
        """ "7 of 27" is a filter's readout; without something to click it reads
        as a fault. The way into the archived view sits beside the number that
        raises the question, not only inside the Filter menu."""
        html = (TEMPLATES / "chats.html").read_text(encoding="utf-8")
        assert 'id="ch-show-archived"' in html
        assert html.index('id="ch-count"') < html.index('id="ch-show-archived"'), (
            "the control belongs next to the count it explains"
        )
        page = PAGE_JS.read_text(encoding="utf-8")
        fn = page[page.index("function syncHiddenNote()") : page.index("// ---- Show-option counts")]
        # Goes through the engine, so this and choosing Archived in the menu are
        # the same act — including growing the chip that takes it back off.
        assert 'toolbar.setFacet("status", "archived", true)' in page
        assert '"Show " + archived + " archived"' in fn
        # Shown ONLY while nothing is applied: that is the state with no control
        # on screen saying the archive exists, and the only one in which this
        # control's own number is the number you would actually get.
        assert 'statusValue() === "active" && !anyFacetApplied() && !searching && archived > 0' in fn
        # …and recomputed after an action, or archiving the last chat leaves a
        # control offering an archive with nothing in it.
        counts = page[page.index("function updateSegmentCounts()") :]
        assert "syncHiddenNote();" in counts[: counts.index("\n  }")]

    def test_the_engine_exposes_the_facet_setter_it_needs(self):
        js = TOOLBAR_JS.read_text(encoding="utf-8")
        api = js[js.index("    return {\n      apply: apply") :]
        assert "setFacet: setFacet," in api[: api.index("};")]
        # `setSegment` stays exposed for /library's tabs.
        assert "setSegment: setSegment," in api[: api.index("};")]


# ── The rail is a working set now ─────────────────────────────────────────


class TestRailWorkingSet:
    def test_rail_caps_recents_under_a_chats_destination(self, web_client, admin_cookie, monkeypatch):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        _enable_chat(web_client, monkeypatch)
        rail = web_client.get("/library", cookies=admin_cookie).text
        rail = rail.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
        assert ">Chats<" in rail and ">Recent chats<" not in rail and ">Pinned<" not in rail
        assert "Show less" not in rail and "rail-history-more" not in rail
        recent = rail.split('id="rail-chats"', 1)[1].split("</section>", 1)[0]
        assert '<a class="rail-history-all" href="/chats">View all</a>' in recent
        assert recent.index('class="rail-history-all"') < recent.index('id="chat-list"'), "View all heads the feed"
        assert 'id="nav-chats"' in rail
        chats_at = rail.index('id="nav-chats"')
        assert rail.index('id="new-chat"') < chats_at, "verb then noun: New chat, then Chats"
        zone = rail[rail.index('class="rail-nav rail-nav-top"') : rail.index('class="rail-nav rail-nav-browse"')]
        assert 'id="nav-chats"' in zone, "the stand-in must survive the collapse the lists don't"
        assert "rail-i--collapsed-only" in zone

    def test_chats_row_is_active_on_the_page_it_leads_to(self, web_client, admin_cookie, monkeypatch):
        """`.on` in the rail means "you are looking at this". /chats is a
        destination like Library or Agents, so it takes the tint there — and only
        there. On /chat the pre-conversation state belongs to New chat above it,
        and an open conversation is marked in the list below; a Chats row lit on
        either would put a second you-are-here marker in the column.

        (The link this row replaced deliberately took NO active state, because a
        quiet footer link tinted like a nav row read as a fourth destination. Now
        that it IS a destination, the tint is the honest signal.)"""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        _enable_chat(web_client, monkeypatch)
        _seed(web_client, title="Something")

        def _classes(path: str) -> list[str]:
            rail = web_client.get(path, cookies=admin_cookie).text
            rail = rail.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
            row = rail[rail.index('id="nav-chats"') - 200 : rail.index('id="nav-chats"')]
            return row[row.rindex('class="') + 7 :].split('"')[0].split()

        assert "on" in _classes("/chats")
        assert "on" not in _classes("/chat")
        assert "on" not in _classes("/library")

    def test_both_renderers_cap_the_feed_and_pins_share_the_budget(self):
        for path in (RAIL_JS, CHAT_JS):
            js = path.read_text(encoding="utf-8")
            assert "RAIL_RECENT_LIMIT" in js, f"{path.name} must cap the rail's recent feed"
            assert re.search(r"RAIL_RECENT_LIMIT\s*=\s*20", js), f"{path.name}: same limit in both renderers"
            assert "slice(0, RAIL_RECENT_LIMIT)" in js
        rail_js = RAIL_JS.read_text(encoding="utf-8")
        assert "function capChats()" in rail_js, "one ten-row budget across pins and recents"
        assert "for (const s of dated.slice(0, RAIL_RECENT_LIMIT))" in rail_js
        assert "for (const s of pinned) pinnedList.appendChild" in rail_js
        chat_js = CHAT_JS.read_text(encoding="utf-8")
        assert "shown.filter(s => !s.pinned && !_isBackgroundRun(s)).slice(0, RAIL_RECENT_LIMIT)" in chat_js
        assert "for (const s of shown.filter(s => s.pinned)) pinnedUl.appendChild" in chat_js

    def test_rail_renders_no_date_group_headers(self):
        """At five rows a date header labels a boundary the list is too short to
        have — "Older" sat inside a section already labelled "Recent". Topnav
        keeps its five buckets, so the grouping helper stays, topnav-only."""
        rail_js = RAIL_JS.read_text(encoding="utf-8")
        assert "cloud-chat-list-group-header" not in rail_js
        assert "groupByDate" not in rail_js
        chat_js = CHAT_JS.read_text(encoding="utf-8")
        assert "Earlier this week" in chat_js, "topnav keeps its date buckets"
        assert "boundaryLabel" not in chat_js, "the rail's two-bucket variant is retired"
        css = (STATIC / "css" / "rail.css").read_text(encoding="utf-8")
        assert 'html[data-ui-layout="rail"] .rail-history .cloud-chat-list-group-header {' not in css

    # `test_topnav_reaches_the_page_too` was here: the topnav's conversations
    # column carried its own "View all chats" link, because the rail's link was
    # the rail's alone. Wave 0 (2026-08) retired that chrome, and the rail
    # answers reachability with a Chats DESTINATION ROW rather than a link
    # inside the conversation region — deliberately, since a way out cannot
    # live in the one part of the rail that collapse hides. That row is pinned
    # by tests/test_ui_layout_theme.py::TestRailChatsDestination.


def test_a_sidebar_change_reaches_the_chats_list_in_place():
    from pathlib import Path

    static = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js"
    rail = (static / "rail_history.js").read_text()
    for change in ("announceChange({ id, pinned })", "announceChange({ id: s.id, title })", "announceChange({ id, archived: true })"):
        assert change in rail, change
    page = (static / "chats_page.js").read_text()
    listener = page.split('document.addEventListener("agnes:chat-session-changed"', 1)[1].split("});", 1)[0]
    assert "setRowPinned(row, change.pinned)" in listener
    assert "setRowTitle(row, change.title)" in listener
    assert "setRowArchived(row, true)" in listener
    assert "afterMutation(FROM_RAIL)" in listener, "settle the page without bouncing the change back to the rail"
    assert "source !== FROM_RAIL && window.railChatHistory" in page


def test_a_row_menu_action_hands_focus_back():
    from pathlib import Path

    menu = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "components" / "chat_row_menu.js").read_text()
    assert "}).then(() => returnFocus(from, inRail, list));" in menu
    ret = menu.split("function returnFocus(from, inRail, list) {", 1)[1].split("\n  }\n", 1)[0]
    assert "active !== document.body) return;" in ret, "never steal focus the user already moved"
    assert "isShown(from) ? from : null" in ret, "a row a filter just hid cannot take focus"
    assert "b.dataset.sessionId === sid && isShown(b)" in ret, "a re-rendered row is found again by its conversation"
    assert 'const scope = inRail ? document.querySelector(".rail") : list;' in ret, "never hand focus to the same chat in the other list, which may be about to re-render"
    assert 'getElementById("rail-chats-toggle")' in ret, "an archived rail row hands focus to the Chats heading"
    assert 'list.querySelectorAll(".chat-rowmenu-btn")).find(isShown)' in ret, "elsewhere the nearest visible row takes it"
    assert "el.getClientRects().length > 0" in menu
    assert "btn.dataset.sessionId = String(opts.session.id)" in menu
