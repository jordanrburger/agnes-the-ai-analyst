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
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db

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
    from app.auth import access

    monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
    web_client.app.state.chat_config = SimpleNamespace(enabled=True)


def _seed(
    web_client,
    *,
    title,
    pinned=False,
    archived=False,
    messages=1,
    email="admin@test.com",
    agent_id=None,
    surface=Surface.WEB,
):
    repo = web_client.app.state.chat_repo
    s = repo.create_session(user_email=email, surface=surface, title=title, agent_id=agent_id)
    for i in range(messages):
        role = "user" if i % 2 == 0 else "assistant"
        repo.append_message(session_id=s.id, role=role, content=f"{role} {i} in {s.id}")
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

    def test_a_named_agent_conversation_is_not_listed(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        sid = _seed(web_client, title="Q3 churn", agent_id="agt_dh")
        orphan = _seed(web_client, title="Lost agent", agent_id="agt_missing")

        page = web_client.get("/_legacy/chats", cookies=admin_cookie).text
        assert f'data-item-id="{sid}"' not in page
        assert f'data-item-id="{orphan}"' not in page

    def test_a_named_agent_link_opens_on_the_agents_page(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        sid = _seed(web_client, title="Q3 churn", agent_id="agt_dh", messages=2)

        by_agent = web_client.get("/chat?agent=delivery-health", cookies=admin_cookie, follow_redirects=False)
        by_session = web_client.get(f"/chat?session={sid}", cookies=admin_cookie, follow_redirects=False)
        asking = web_client.get(
            "/chat?agent=delivery-health&q=Why%20did%20churn%20rise%3F", cookies=admin_cookie, follow_redirects=False
        )

        assert by_agent.headers["location"] == "/agents?open=agt_dh"
        assert by_session.headers["location"] == "/agents?open=agt_dh"
        assert asking.headers["location"] == "/agents?open=agt_dh&ask=Why%20did%20churn%20rise%3F"

    def test_an_earlier_conversation_carries_its_session_to_the_agents_page(
        self, web_client, admin_cookie, monkeypatch
    ):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        earlier = _seed(web_client, title="Old", agent_id="agt_dh", messages=2, archived=True)
        _seed(web_client, title="Current", agent_id="agt_dh", messages=2)

        r = web_client.get(f"/chat?session={earlier}", cookies=admin_cookie, follow_redirects=False)

        assert r.headers["location"] == f"/agents?open=agt_dh&session={earlier}"

    @staticmethod
    def _as_topic(web_client, monkeypatch, sid, *, topics_on=True):
        import dataclasses

        import app.chat.agent_conversations as conversations

        repo = web_client.app.state.chat_repo
        real = repo.get_session

        def get_session(session_id):
            session = real(session_id)
            if session is None or session_id != sid:
                return session
            if dataclasses.is_dataclass(session):
                return dataclasses.replace(session, agent_thread="topic")
            return session.model_copy(update={"agent_thread": "topic"})

        monkeypatch.setattr(repo, "get_session", get_session)
        monkeypatch.setattr(conversations, "topics_enabled", lambda: topics_on)

    def test_a_topic_link_opens_the_topic_on_the_agents_page(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        topic = _seed(web_client, title="Q3 churn", agent_id="agt_dh", messages=2)
        self._as_topic(web_client, monkeypatch, topic)

        r = web_client.get(f"/chat?session={topic}", cookies=admin_cookie, follow_redirects=False)

        assert r.headers["location"] == f"/agents?open=agt_dh&session={topic}"

    def test_a_topic_link_stays_in_chat_when_topics_are_off(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, id="agt_dh", name="Delivery Health", slug="delivery-health")
        topic = _seed(web_client, title="Q3 churn", agent_id="agt_dh", messages=2)
        self._as_topic(web_client, monkeypatch, topic, topics_on=False)

        r = web_client.get(f"/chat?session={topic}", cookies=admin_cookie, follow_redirects=False)

        assert f"session={topic}" not in r.headers.get("location", "")

    def test_a_topic_link_stays_in_chat_when_the_agent_is_not_yours_to_run(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        self._agent(web_client, uid="someone-else", id="agt_x", name="Not Shared", slug="not-shared")
        topic = _seed(web_client, title="Q3 churn", agent_id="agt_x", messages=2)
        self._as_topic(web_client, monkeypatch, topic)

        r = web_client.get(f"/chat?session={topic}", cookies=admin_cookie, follow_redirects=False)

        assert f"session={topic}" not in r.headers.get("location", "")

    def test_the_default_agent_wears_the_glyph_and_the_instance_name(self, web_client, admin_cookie, monkeypatch):
        """Its row is literally named "Default", which answers "who am I talking
        to" with the mechanism — so the instance's own brand is the answer, and
        the mark is a glyph because there is no specific agent to name."""
        _enable_chat(web_client, monkeypatch)
        from src.repositories import agents_repo

        default_id = agents_repo().get_or_create_default("admin1")["id"]
        sid = _seed(web_client, title="Which tables have no owner?", agent_id=default_id)

        cell = self._agent_cell(web_client.get("/_legacy/chats", cookies=admin_cookie).text, sid)

        assert "agent-mark--default" in cell
        assert "agent-mark-ico" in cell, "the default agent wears a glyph, never letters"
        assert "Default" not in cell

    def test_a_deleted_agent_conversation_is_not_listed(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        from src.repositories import agents_repo

        self._agent(web_client, id="agt_rq", name="Revenue QA", slug="revenue-qa")
        agents_repo().soft_delete("agt_rq")
        sid = _seed(web_client, title="Revenue reconciliation", agent_id="agt_rq")

        assert f'data-item-id="{sid}"' not in web_client.get("/_legacy/chats", cookies=admin_cookie).text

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

        cell = self._agent_cell(web_client.get("/_legacy/chats", cookies=admin_cookie).text, sid)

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

        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text

        assert sid not in html
        assert "Preview scratch turn" not in html

    def test_a_cli_session_is_not_called_automated(self, web_client, admin_cookie, monkeypatch):
        """`agnes chat <slug>` opens a `Surface.API` session exactly as a
        schedule does. Keying "nobody started this" on the SURFACE therefore
        told someone the conversation they were typing in their terminal was
        machine-generated — and dropped it out of their own sidebar."""
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Terminal session", surface=Surface.API)

        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text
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

        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text

        assert "Automated" in html


# ── The page ──────────────────────────────────────────────────────────────


class TestChatsPage:
    def test_page_is_chat_gated_like_the_chat_page(self, web_client, admin_cookie, monkeypatch):
        """No grant (or chat disabled) → bounced home, not 403: same contract as
        /chat, whose rail link is hidden for these callers too. This guards the
        direct URL hit."""
        web_client.app.state.chat_config = SimpleNamespace(enabled=False)
        resp = web_client.get("/_legacy/chats", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 307, "same redirect the chat page issues"
        assert resp.headers["location"] == "/"

        # The route resolves the gate through the module at call time, so
        # patching the attribute is enough (no dependency override needed).
        from app.auth import access

        monkeypatch.setattr(access, "can_access", lambda *a, **k: False)
        web_client.app.state.chat_config = SimpleNamespace(enabled=True)
        resp = web_client.get("/_legacy/chats", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 307

    def test_a_row_previews_its_newest_message_as_plain_text(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        sid = _seed(web_client, title="Quarterly revenue")
        repo = web_client.app.state.chat_repo
        repo.append_message(session_id=sid, role="user", content="How did Q3 go?")
        repo.append_message(
            session_id=sid, role="assistant", content="## Summary\n\nRevenue grew **12%** in [Q3](http://x)."
        )

        rows = web_client.get("/api/chat/overview", cookies=admin_cookie).json()["rows"]

        assert [r["last_message_preview"] for r in rows if r["id"] == sid] == ["Summary Revenue grew 12% in Q3."]

    def test_lists_only_asked_chats_once_each_titled_from_the_question(self, web_client, admin_cookie, monkeypatch):
        _enable_chat(web_client, monkeypatch)
        repo = web_client.app.state.chat_repo
        empty = _seed(web_client, title=None, messages=0)
        older = _seed(web_client, title="Summarize a document", messages=0)
        newer = _seed(web_client, title="Summarize a document", messages=0)
        untitled = _seed(web_client, title=None, messages=0)
        repo.append_message(session_id=older, role="user", content="Summarize a document")
        repo.append_message(session_id=newer, role="user", content="Summarize a document")
        repo.append_message(session_id=untitled, role="user", content="Which region sells more? Asking for Q3.")

        rows = web_client.get("/api/chat/overview", cookies=admin_cookie).json()["rows"]
        titles = {r["id"]: r["title"] for r in rows}

        assert empty not in titles
        assert older not in titles
        assert titles[newer] == "Summarize a document"
        assert titles[untitled] == "Which region sells more"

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

        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text
        assert 'data-pinned="1"' in _row(html, sid)

        r = web_client.put(f"/api/chat/sessions/{sid}/archived", json={"archived": True}, cookies=admin_cookie)
        assert r.status_code == 200, r.text
        assert repo.get_session(sid).pinned_at is None, "archiving must clear the pin"

        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text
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
        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text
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
        html = web_client.get("/_legacy/chats", cookies=admin_cookie).text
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
        real_conn = repo._shared_conn

        class _ProbingConn:
            def __init__(self, inner):
                self._inner = inner

            def cursor(self):
                return self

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


# ── Nothing in the list may be unreachable ────────────────────────────────
#
# The default view excludes archived conversations, so the count read "7 of 27
# chats" with no control anywhere near it and a search for a hidden chat's own
# title returned nothing: twenty conversations that were put away looked
# exactly like twenty that were lost (#1974).


class TestNothingIsUnreachable:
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


# ── The rail is a working set now ─────────────────────────────────────────


class TestRailWorkingSet:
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

    # `test_topnav_reaches_the_page_too` was here: the topnav's conversations
    # column carried its own "View all chats" link, because the rail's link was
    # the rail's alone. Wave 0 (2026-08) retired that chrome, and the rail
    # answers reachability with a Chats DESTINATION ROW rather than a link
    # inside the conversation region — deliberately, since a way out cannot
    # live in the one part of the rail that collapse hides. That row is pinned
    # by tests/test_ui_layout_theme.py::TestRailChatsDestination.
