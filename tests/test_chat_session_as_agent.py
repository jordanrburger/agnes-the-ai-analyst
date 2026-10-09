"""Running a named agent from web chat (AGT-6).

The headline complaint was "agents can't be used — their tab only configures
them". The runtime was never missing: ``ChatManager.create_session(agent_id=)``
and ``build_profile`` are surface-agnostic and are exactly what
``POST /api/v1/agents/{slug}/sessions`` already used. Web chat was simply never
wired to them, so every browser session ran as the caller's default agent
whatever they had built.

Three things worth pinning beyond "it works":

* **Ownership.** Naming another user's slug must not hand the caller a persona
  assembled from grants that are not theirs. 404, not 403 — a distinct status
  would confirm that someone else's agent exists.
* **The default path is untouched.** No ``agent_slug`` still resolves to the
  caller's default, because every existing session and its attribution depend
  on that.
* **Sharing (C2.3).** An agent shared to a group the caller belongs to
  (``ResourceType.AGENT``) now DOES resolve for web chat — addressed by the
  agent's id, since a slug is only meaningful in its owner's own namespace.
  See ``docs/superpowers/plans/2026-08-26-one-agent-model.md`` §C2.3.
"""

from __future__ import annotations

import re

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _chat_granted():
    """Chat is an RBAC resource (``require_resource_access(CHAT, "chat")``).

    Granted to Everyone here rather than stubbed, so these run through the same
    gate a browser does — the point of the feature is the real request path.
    """
    import uuid

    from src.db import get_system_db

    conn = get_system_db()
    grp = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()
    if grp:
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'chat', 'chat', 'available', CURRENT_TIMESTAMP, 'test') "
            "ON CONFLICT DO NOTHING",
            [str(uuid.uuid4()), grp[0]],
        )
    conn.close()


def _make_agent(seeded_app, token: str, name: str) -> dict:
    resp = seeded_app["client"].post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _chat_or_skip(seeded_app, **body):
    """POST a session, skipping the test when chat is disabled in this env."""
    resp = seeded_app["client"].post("/api/chat/sessions", json=body, headers=_auth(seeded_app["analyst_token"]))
    if resp.status_code in (403, 503):
        pytest.skip(f"chat unavailable in this environment ({resp.status_code})")
    return resp


class TestResolverOwnership:
    """``_resolve_agent_id`` direct — the security-relevant half.

    Tested at the function rather than only through the endpoint because chat
    is RBAC-gated and not enabled for every environment, and a skipped test
    proves nothing about who may run whose agent.

    C2.3 (shared-agent runtime) widened this from "owned only" to "owned or
    shared via a ResourceType.AGENT grant" — see
    ``test_a_shared_agents_id_resolves_for_a_grantee`` below for the new
    half; the un-shared cases below are unchanged.
    """

    def test_my_own_slug_resolves_to_my_agent(self, seeded_app):
        from app.api.chat import _resolve_agent_id

        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Mine To Run")
        got = _resolve_agent_id(agent["slug"], {"id": "analyst1", "email": "analyst@example.com"})
        assert got == agent["id"]

    def test_another_users_slug_does_not_resolve(self, seeded_app):
        from fastapi import HTTPException

        from app.api.chat import _resolve_agent_id

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Not Yours")
        with pytest.raises(HTTPException) as exc:
            _resolve_agent_id(theirs["slug"], {"id": "analyst1", "email": "a@example.com"})
        assert exc.value.status_code == 404, "a foreign slug resolved, or leaked its existence with a 403"

    def test_a_shared_agents_id_resolves_for_a_grantee(self, seeded_app):
        """A grantee cannot borrow the owner's SLUG (that namespace is the
        owner's alone — see ``test_another_users_slug_does_not_resolve``
        above), but resolves fine by the agent's id once shared to a group
        they belong to."""
        from app.api.chat import _resolve_agent_id
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Shared To Me")

        conn = get_system_db()
        grp = UserGroupsRepository(conn).create(name="chat-shared-agent-grp", created_by="admin1")
        UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
        ResourceGrantsRepository(conn).create(grp["id"], "agent", theirs["id"], assigned_by="admin1")
        conn.close()

        got = _resolve_agent_id(theirs["id"], {"id": "analyst1", "email": "analyst@test.com"})
        assert got == theirs["id"]

    def test_an_unknown_slug_does_not_resolve(self):
        from fastapi import HTTPException

        from app.api.chat import _resolve_agent_id

        with pytest.raises(HTTPException) as exc:
            _resolve_agent_id("no-such-agent", {"id": "analyst1", "email": "a@example.com"})
        assert exc.value.status_code == 404

    def test_no_slug_falls_back_to_the_default_agent(self):
        from app.api.chat import _resolve_agent_id
        from src.repositories import agents_repo

        got = _resolve_agent_id(None, {"id": "analyst1", "email": "a@example.com"})
        assert got == agents_repo().get_or_create_default("analyst1")["id"]


class TestSpawnAsNamedAgent:
    def test_a_session_can_run_as_one_of_my_agents(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Release Writer")
        resp = _chat_or_skip(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_sessions_repo

        row = chat_sessions_repo().get(resp.json()["id"])
        assert row is not None
        assert row.get("agent_id") == agent["id"], (
            "the session was attributed to the default agent, so the persona the caller built is not the one running"
        )

    def test_no_slug_still_uses_the_default_agent(self, seeded_app):
        """The pre-existing path, unchanged — every old session depends on it."""
        resp = _chat_or_skip(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo, chat_sessions_repo

        row = chat_sessions_repo().get(resp.json()["id"])
        default_id = agents_repo().get_or_create_default("analyst1")["id"]
        assert row.get("agent_id") == default_id


class TestOwnership:
    def test_an_unknown_slug_is_refused(self, seeded_app):
        resp = _chat_or_skip(seeded_app, surface="web", agent_slug="no-such-agent")
        assert resp.status_code == 404

    def test_another_users_agent_is_refused(self, seeded_app):
        """Owner-scoped lookup: the admin's agent must not resolve for the
        analyst by SLUG — a slug is only meaningful in its owner's own
        namespace (see ``test_a_shared_agent_is_accepted_by_id`` below for
        the id-shaped, actually-shared case)."""
        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Admins Agent")
        resp = _chat_or_skip(seeded_app, surface="web", agent_slug=theirs["slug"])
        assert resp.status_code == 404, (
            "a foreign slug resolved — the caller would get a persona built on grants that are not theirs"
        )

    def test_a_shared_agent_is_accepted_by_id(self, seeded_app):
        """C2.3: once shared (a ``ResourceType.AGENT`` grant via a group the
        caller belongs to), a non-owner CAN open a web-chat session against
        the agent — addressed by its id, since its slug lives in the
        owner's namespace."""
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Shared Via Chat")

        conn = get_system_db()
        grp = UserGroupsRepository(conn).create(name="chat-shared-agent-e2e-grp", created_by="admin1")
        UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
        ResourceGrantsRepository(conn).create(grp["id"], "agent", theirs["id"], assigned_by="admin1")
        conn.close()

        resp = _chat_or_skip(seeded_app, surface="web", agent_slug=theirs["id"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_sessions_repo

        row = chat_sessions_repo().get(resp.json()["id"])
        assert row.get("agent_id") == theirs["id"]

    def test_a_restricted_principal_is_refused_not_crashed(self):
        """An agent session may not open a chat session — 403, not 500.

        `require_resource_access` hands back a frozen dataclass for a restricted
        principal, so the handler's `user["id"]` raises TypeError and the caller
        used to get a 500. The hazard predates `agent_slug`; that field is what
        gives it teeth, since naming a slug is how one agent would pick up
        another agent's persona. Asserted at the guard rather than end-to-end:
        the route is what has to refuse, whichever principal type arrives.
        """
        from fastapi import HTTPException

        from app.api.chat import _reject_restricted_principal
        from app.auth.session_principal import PRINCIPAL_TYPES

        assert PRINCIPAL_TYPES, "no restricted principal types to guard against"
        for cls in PRINCIPAL_TYPES:
            probe = object.__new__(cls)  # no ctor args — only isinstance matters
            with pytest.raises(HTTPException) as exc:
                _reject_restricted_principal(probe, "start a conversation")
            assert exc.value.status_code == 403

        # And a normal dict caller passes straight through.
        _reject_restricted_principal({"id": "u1", "email": "a@b.c"}, "start a conversation")


class TestTheWiringIsPresent:
    """The page half — a card that cannot be clicked is still unusable."""

    @pytest.fixture(autouse=True)
    def _rail(self, monkeypatch):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")

    def test_the_agents_page_offers_a_chat_action(self, seeded_app):
        resp = seeded_app["client"].get("/agents", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert "/chat?agent=" in resp.text, "no way to reach an agent from its card"

    def test_the_work_in_progress_caveat_is_gone(self, seeded_app):
        """It apologised for exactly the thing that now works."""
        resp = seeded_app["client"].get("/agents", headers=_auth(seeded_app["analyst_token"]))
        assert "Work in progress" not in resp.text
        assert "Actually running them" not in resp.text


class TestAgentSlugDeepLinkDoesNotRaceASessionDeepLink:
    """Static-source guard, same shape as test_chat_surface_badge.py.

    `_maybeOpenInitialSession` nulls `_initialSessionId` synchronously but
    defers the actual `openSession` call into a `requestAnimationFrame`
    callback — so `currentChatId` is still unset immediately after calling
    it, even when a session deep-link (`data-initial-session`) is about to
    open. The `?agent=` spawn must check whether that deep-link EXISTED, not
    only `currentChatId`, or the two race and open two sessions.
    """

    def _js(self) -> str:
        from pathlib import Path

        return Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

    def test_agent_slug_spawn_is_gated_on_a_pending_session_deep_link(self):
        js = self._js()
        assert "_hadInitialSession" in js
        # The agent-slug and artifact deep links share one spawn (a combined
        # link must create ONE session), gated on the same pre-open flag.
        marker = "if ((_agentSlug || _artifactId) && !currentChatId && !_hadInitialSession)"
        assert marker in js, "the agent-slug spawn no longer checks the captured pre-open flag"

    def test_the_flag_is_captured_before_the_deep_link_is_consumed(self):
        js = self._js()
        capture = "const _hadInitialSession = !!_initialSessionId;"
        idx_capture = js.index(capture)
        idx_open_call = js.index("_maybeOpenInitialSession();", idx_capture)
        # Must read _initialSessionId before the call that nulls it — reading
        # it after would always see null and defeat the guard.
        assert idx_capture < idx_open_call


class TestEveryChatRouteRefusesARestrictedPrincipal:
    """`require_resource_access` hands back a FROZEN DATACLASS for a restricted
    principal, so any handler that subscripts `user` returns 500 where 403 is
    the answer. Seven routes on this router carry `_reject_restricted_principal`
    for that reason; `GET /sessions` did not, which surfaced while adding the
    `agent_id` projection to it.

    Asserted structurally over the whole router rather than one route at a time:
    the failure mode is a route that FORGETS the guard, and a per-route test can
    only ever pin the routes someone remembered to write one for.
    """

    #: Routes that subscript `user` and do NOT yet carry the guard. These are
    #: NOT blessed — each needs a co-presence decision that this change is the
    #: wrong place to make, because for these three a restricted principal may
    #: have a legitimate meaning and adding the guard blind would break
    #: co-drive rather than harden it:
    #:
    #:   reissue_ticket  — a co-session participant plausibly needs a WS ticket
    #:                     to attach to the conversation it is party to.
    #:   list_messages   — likewise for reading the transcript it is party to.
    #:   archive_session — a mutation, so probably SHOULD be guarded, but it is
    #:                     the owner's shelf and the answer depends on the same
    #:                     co-presence model as the two above.
    #:
    #: The set is a RATCHET BASELINE, not an allow-list to grow: it exists so a
    #: NEW route cannot quietly join them. Shrink it, never extend it.
    UNRESOLVED = frozenset({"reissue_ticket", "list_messages", "archive_session"})

    def test_no_new_handler_subscripts_user_without_the_guard(self):
        import inspect

        from app.api import chat as chat_api

        src = inspect.getsource(chat_api)
        # Split on handler definitions so each body can be inspected alone.
        bodies = src.split("\n@router.")[1:]
        missing = set()
        for body in bodies:
            if "async def " not in body:
                continue
            name = body.split("async def ", 1)[-1].split("(", 1)[0]
            guarded = "_reject_restricted_principal(user" in body or "isinstance(user, PRINCIPAL_TYPES)" in body
            if 'user["' in body and not guarded:
                missing.add(name)
        new_gaps = missing - self.UNRESOLVED
        assert not new_gaps, (
            "these chat handlers subscript `user` without refusing a restricted "
            f"principal first, so they 500 instead of 403: {sorted(new_gaps)}"
        )
        # And the baseline must shrink, not rot: a name that no longer has the
        # gap has to leave the set, or the set stops describing anything.
        assert self.UNRESOLVED <= missing, (
            f"UNRESOLVED names a handler that now carries the guard — remove it: {sorted(self.UNRESOLVED - missing)}"
        )


class TestTheSessionSaysWhichAgentItRunsAs:
    """``agent_id`` on the wire.

    The column has existed since v101 and both backends already round-trip it
    into ``ChatSession``; it was simply never projected into a response. That
    omission is what made the composer's agent picker impossible: a client that
    reopens a conversation had no way to learn who it was with, so the control
    could neither label it nor disable itself honestly.
    """

    def test_creating_a_session_reports_its_agent(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Named On The Wire")
        resp = _chat_or_skip(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text
        assert resp.json().get("agent_id") == agent["id"]

    def test_the_default_path_reports_the_default_agent(self, seeded_app):
        """Never null: an unnamed web session is attributed to the default
        agent, so a client tells "named" from "default" by comparing against the
        ``is_default`` row in ``GET /api/v1/agents`` — not by null-checking here."""
        resp = _chat_or_skip(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo

        assert resp.json().get("agent_id") == agents_repo().get_or_create_default("analyst1")["id"]

    def test_listing_sessions_reports_each_agent(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Listed On The Wire")
        created = _chat_or_skip(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        listed = seeded_app["client"].get("/api/chat/sessions", headers=_auth(seeded_app["analyst_token"]))
        assert listed.status_code == 200, listed.text
        row = next((s for s in listed.json() if s["id"] == created.json()["id"]), None)
        assert row is not None, "the just-created session is missing from the list"
        assert row.get("agent_id") == agent["id"], (
            "the sidebar cannot tell which agent a conversation is with, so reopening it "
            "cannot restore the picker's label"
        )


class TestTheChatWindowSaysWhoYouAreTalkingTo:
    """Static-source guards, same rationale as the deep-link class above: the
    behaviour lives in browser JS the Python suite cannot execute, but the
    invariants that make it correct are all visible in the source.

    The design these pin REPLACED a picker inside the composer — a "Default"
    pill beside Send. Two things were wrong with it and neither was the label.
    Choosing an agent calls ``newChat(slug)``: it POSTs a NEW session and
    abandons the one on screen, so a control living inside the input promised
    to adjust the message being composed and did the opposite. And the binding
    is permanent (scope, memory notebook, pinned model and token budget are
    fixed at session creation), so there was never a version of it that could
    re-point a conversation. The two jobs it conflated are separated now:
    CHOOSING is one small selector below the composer, SAYING WHO is the
    hero and the thread header.
    """

    def _js(self) -> str:
        from pathlib import Path

        return Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

    def _html(self) -> str:
        from pathlib import Path

        return Path("app/web/templates/chat.html").read_text(encoding="utf-8")

    def _css(self) -> str:
        from pathlib import Path

        return Path("app/web/static/css/chat.css").read_text(encoding="utf-8")

    def test_the_composer_carries_no_agent_control(self):
        """Nothing inside the pill may offer an agent choice.

        Asserted against the template rather than a rendered ``/chat``: the page
        needs a live ``chat_config`` on app state, which the seeded test app does
        not build, so rendering it here would test the fixture.
        """
        html = self._html()
        css = self._css()
        for gone in ('id="chat-agent-btn"', 'id="chat-agent-menu"', 'id="chat-agent-label"'):
            assert gone not in html, f"the composer agent picker is back: {gone}"
        for gone_css in (".cloud-chat-agent-btn", ".cloud-chat-agent-menu", ".cloud-chat-agent-wrap"):
            assert gone_css not in css, f"dead picker styling left behind: {gone_css}"
        js = self._js()
        for gone_js in ("_syncAgentPicker", "_renderAgentMenu", "_agentPillLabel", "initAgentPicker"):
            assert gone_js not in js, f"dead picker code left behind: {gone_js}"
        # The retired composer footer row stays retired.
        assert ".cloud-chat-composer-foot {" not in css, "the footer row is back"
        assert ".rdb-context {" not in re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)

    def test_the_identity_IS_the_switcher(self):
        """The agent's name is the page's heading AND the control that changes
        it — one element answering "who am I talking to" and "how do I change
        that", which is what makes this an empty state per agent rather than
        one screen with a setting attached.

        Three earlier shapes are pinned here by their absence. A pill INSIDE
        the composer beside Send: its position promised it adjusted the message
        being composed, when clicking it abandoned that session for a new one.
        A ROW OF CHIPS, one per agent: right for three and wrong for fifteen.
        And a small outlined chip UNDER the composer, detached from the thing
        it named — which had to stay small because picking from it cost a
        session per click (see `test_picking_an_agent_spends_no_session`).
        """
        html = self._html()
        assert 'id="chat-agent-select"' in html, "no way to choose an agent from the chat page"
        assert 'id="chat-agent-select-menu"' in html
        # In the HERO, above the composer — it is the page's title now.
        assert html.index('id="chat-agent-select"') < html.index('id="chat-form"'), (
            "the identity is back below the composer, detached from the orb it names"
        )
        assert html.index('id="chat-hero"') < html.index('id="chat-agent-select"')
        # A heading to the accessibility tree as well as to the eye: a page
        # whose only title is a <button> has no heading at all.
        ident = html[html.index('id="chat-agent-select"') :][:900]
        assert '<h1 class="cld-identity">' in ident, "the page's title is not a heading"
        # It belongs to the empty state: an agent is bound at session creation,
        # so once there are turns there is nothing left to choose.
        css = self._css()
        assert "#chat-capabilities[hidden] ~ #chat-agent-select" in css, (
            "the selector survives into a live conversation, where it cannot work"
        )
        # And no trace of the chip row it replaced.
        assert "cloud-chat-agent-starter" not in css

    def test_the_identity_still_renders_with_nothing_to_choose(self):
        """One agent is not a choice, but it is still an identity.

        The control used to hide itself below two agents, which was right while
        "who" and "how do I change it" lived in different elements and this was
        only the second. Hiding it now would take the page's heading with it —
        so it renders as TEXT instead, and never offers a menu of one.
        """
        js = self._js()
        block = js[js.index("function _syncAgentSelect()") :]
        block = block[: block.index("\n}\n")]
        assert "wrap.hidden = false;" in block, "the identity hides itself again"
        assert 'classList.toggle("is-static", !canChoose)' in block
        css = self._css()
        assert ".cloud-chat-agent-select.is-static .cloud-chat-agent-select-caret" in css, (
            "a caret over a menu of one is the control lying about what it can do"
        )

    def test_the_selector_is_a_switch_not_a_one_way_door(self):
        """The default agent leads the list, under the instance's brand.

        It was left out for one iteration on the reasoning that it IS the plain
        chat and needs no entry. The cost was that starting a chat with an agent
        stranded you in it: the only way back was "+ New chat", which says
        nothing about agents and reads as "throw this away".

        The entry must not depend on the default agent's ROW existing — it is
        seeded lazily, on the owner's first session as the default, so a caller
        whose sessions have all been with named agents has none and would lose
        the way back in exactly the state that needs it.
        """
        js = self._js()
        block = js[js.index("function _agentSelectRows()") :]
        block = block[: block.index("\n}\n")]
        assert "_defaultAgent() || {is_default: true" in block, (
            "no way back to the default agent when its row has not been seeded yet"
        )
        html = self._html()
        assert "data-brand=" in html[html.index('id="chat-agent-select"') :][:250], (
            "the selector cannot name the default agent without the brand; the "
            'row is called "Default", which names the mechanism'
        )

    def test_the_control_says_it_is_about_agents(self):
        """The ORB says what this is, and the panel's foot says where the rest
        live.

        The identity used to carry a small robot glyph, because a name and a
        caret under the composer read as a model or mode switch. It sits under
        the brand orb now — the one mark a reader already associates with the
        product — so a second glyph on the same axis would be two badges
        stacked, and the name is at heading scale where a 15px icon beside it
        reads as debris.
        """
        html = self._html()
        assert "cld-orb-img" in html, "the hero lost its focal mark"
        assert html.index("cld-orb-img") < html.index('id="chat-agent-select-btn"'), (
            "the orb must lead the identity it introduces"
        )
        assert "Manage agents" in html, "no route to the page that lists them all"

    def test_switching_agents_releases_the_session_it_leaves(self):
        """A session goes live the moment the browser attaches, and the per-user
        concurrency cap counts live sessions — so three abandoned empty ones make
        the next create fail with 429. Starting a chat with one agent, changing
        your mind and starting one with another is three sessions in four
        seconds, and the third click was refused.

        `create_session` soft-archives prior empty web sessions already, but
        AFTER the cap check and only in the database — the live session holding
        the slot survives it. Archiving through the endpoint is what releases
        one: it kills the sandbox and drops the row from the live registry.
        """
        js = self._js()
        block = js[js.index("async function _releaseEmptyCurrentSession()") :]
        block = block[: block.index("\n}")]
        assert "if (!currentChatId || _sessionHasTurns || !_sessionEmptyConfirmed) return;" in block, (
            "a conversation with turns in it is somebody's work; never archive it"
        )
        assert "/archived" in block and "archived: true" in block, (
            "the empty session is not archived, so its live slot is never released"
        )
        # Every door into a new session goes through newChat, so releasing there
        # covers the selector, the deep link and "+ New chat" at once.
        assert "await _releaseEmptyCurrentSession();" in js[js.index("async function newChat(") :][:200]

    def test_releasing_a_session_needs_proof_that_it_is_empty(self):
        """`!_sessionHasTurns` means "empty, unknown, or unreadable", and this
        function may only act on the first.

        A history fetch that failed (offline, a 500) or was superseded leaves
        exactly the same absence of turns as an empty conversation — so the
        release archived REAL conversations, which then left the history rail
        while their transcript kept growing, recoverable only through /chats →
        Archived → Restore if you knew to look. The flag it now also requires
        is set in one place only: the branch where a successful fetch came back
        with zero messages.
        """
        js = self._js()
        assert "let _sessionEmptyConfirmed = false;" in js, "the confirmed-empty flag is gone"

        # Set on proof, and only there.
        history = js[js.index("async function loadAndRenderHistory(") :]
        history = history[: history.index("\n}\n")]
        assert history.index("_sessionEmptyConfirmed = true;") > history.index("if (history.length === 0) {"), (
            "the flag is raised outside the successful-and-empty branch"
        )
        error_branch = history[: history.index("if (history.length === 0) {")]
        assert "_sessionEmptyConfirmed = true" not in error_branch, (
            "a failed or superseded history fetch must never count as proof of emptiness"
        )

        # Cleared on every open, so a stale `true` from the previous
        # conversation cannot authorize archiving the next one.
        opener = js[js.index("async function openSession(") :]
        opener = opener[: opener.index("await loadAndRenderHistory(")]
        assert "_sessionEmptyConfirmed = false;" in opener, "the flag survives into the next conversation"

    def test_a_turn_this_tab_did_not_start_also_clears_the_verdict(self):
        """Turns start without this tab sending anything: in a co-drive session
        the peer's first message begins a shared turn and its frames stream in
        here.

        While the verdict stayed true through such a turn, this tab's next
        "+ New chat" archived — and killed — a conversation somebody else was
        in the middle of (Devin review on this PR). Every frame that proves a
        turn exists has to say so.
        """
        js = self._js()
        assert "function _noteIncomingActivity()" in js, "nothing clears the verdict for incoming turns"

        handler = js[js.index("function handleFrame(") :]
        handler = handler[: handler.index('case "full_refresh"')]
        for kind in ("token", "assistant_message", "tool_call"):
            case_at = handler.index(f'case "{kind}":')
            # The call must be the first thing the case does — a frame that
            # proves activity must not be able to return early past it.
            assert "_noteIncomingActivity();" in handler[case_at : case_at + 220], (
                f"an incoming {kind} frame leaves the conversation looking empty"
            )

    def test_the_cap_failure_says_whose_problem_it_is(self):
        """ "Could not start a chat with that agent" blamed the agent for a slot
        the reader is holding themselves.

        Asserted on the branch and what it names, not on one exact sentence:
        the copy is now selected by the server's ``concurrency_cap`` code
        rather than by spotting "429" in a status line (an upstream model
        quota answers 429 too, and deleting conversations does nothing about
        that one).
        """
        js = self._js()
        assert "function _agentStartMessage" in js
        body = js[js.index("function _agentStartMessage") :][:1400]
        assert 'code === "concurrency_cap"' in body, "the cap branch no longer keys on the server's code"
        cap_copy = body[body.index('code === "concurrency_cap"') :]
        # The sentence itself lives in chat_errors.js's SAY, shared with the
        # upload dialogs and the transcript — this branch must REFERENCE it,
        # not restate it. The cap once had three different wordings across
        # those three call sites, one naming a "close" control that does not
        # exist; tests/test_chat_upstream_rate_limit_copy.py pins the wording.
        assert "SAY.conversationCap" in cap_copy[:200], cap_copy[:400]

    def test_an_agent_gets_its_OWN_starters_not_the_instance_set(self):
        """An agent's starters are the `example_questions` of the data packages
        in its scope — admin-authored, per package, in scope by construction.

        The landing used to withhold suggestions from a named agent entirely,
        and that was right at the time: the only set available was computed
        from what the DEPLOYMENT holds and offered to everyone, so under an
        agent's name it read as that agent's own with nothing behind it. The
        fix was never to hide them, it was to have something true to show —
        `_chat_agent_reach` resolves the scope server-side and embeds it.

        An agent with no NAMED scope reaches whatever its owner reaches, so it
        falls back to the instance set, which is the honest answer for it.
        """
        html = self._html()
        assert 'id="chat-agent-reach-data"' in html, (
            "the per-agent scope is not embedded, so a switch cannot recompose "
            "without a round-trip — which is exactly the blink it must avoid"
        )
        js = self._js()
        # The scope bit rides along with the starters. An agent scoped to
        # nothing readable and the plain chat both arrive with an empty list,
        # and only one of them may fall back to the instance-wide set: under a
        # scoped agent's name that fallback produced the admin's "Who can see
        # what?" governance card, which has nothing to do with the agent.
        assert "updateDashboardSuggestions(null, starters, {" in js
        assert "named: !!agent," in js
        from pathlib import Path

        dash = Path("app/web/static/js/chat_dashboard.js").read_text(encoding="utf-8")
        assert "export function updateDashboardSuggestions(sessions, agentStarters, opts)" in dash
        # There is no client-side fallback left to guard. The row renders the
        # starters the server resolved for the SELECTED agent and nothing else
        # — the only client-side content is the two product questions for a
        # reader who can reach no data at all — so a named agent with nothing
        # offerable can no longer inherit the instance's own tasks, which is
        # where the admin governance card came from.
        code = "\n".join(ln for ln in dash.splitlines() if not ln.lstrip().startswith("//"))
        assert "buildSuggestedActions" not in code, "the client is deriving its own suggestion set again"
        assert "zeroInstanceActions(isAdmin)" in code, "the zero-reach product questions are the one client-side set"
        css = self._css()
        assert ".cloud-chat-main.has-agent-intro > #chat-suggested" not in css, "the blanket withholding rule is back"

    def test_the_default_agent_is_never_badged(self):
        """The plain chat is the unmarked case. Badging every conversation with
        the brand name is how a badge stops being read — which is exactly what
        happened to the muted label under the send button that this replaced."""
        js = self._js()
        block = js[js.index("function _namedAgentForSession()") :]
        block = block[: block.index("\n}")]
        assert "a.is_default" in block and "return null" in block, (
            "the default agent now announces itself like a named one"
        )

    def test_the_hero_says_who_for_EVERY_agent_including_the_default(self):
        """One identity slot, always filled.

        There used to be a SEPARATE block — "You're chatting with Delivery
        Health agent" — that appeared only for a non-default agent and only
        before the first turn, plus eight CSS rules whose whole job was
        switching off the generic heading, lede, trust line, action,
        suggestions and tools offer whenever it did. Two ways to say who was
        answering, and neither said it in the ordinary case: a returning reader
        on the plain chat got nothing to orient against at all.

        The hero says it once, for everyone, so there is nothing to suppress.
        """
        html = self._html()
        assert 'id="chat-agent-intro"' not in html, "the second identity block is back"
        assert "cld-agent-intro-kind" not in html
        assert 'id="chat-agent-desc"' in html, "the agent's description has no slot"
        assert 'id="chat-agent-reach"' in html, "nothing says what the agent can reach"
        # The description renders SERVER-SIDE for the default agent, so a
        # returning reader has it before any script runs.
        assert "data-fallback=" in html[html.index('id="chat-agent-desc"') :][:400]
        js = self._js()
        assert 'aside.classList.toggle("has-agent-intro", !!agent)' not in js
        css = self._css()
        for retired in (
            ".cloud-chat-capabilities.has-agent-intro > .rdb-ask-heading",
            ".cloud-chat-capabilities.has-agent-intro > .cld-lede",
            ".cloud-chat-capabilities.has-agent-intro > .cld-greet",
        ):
            assert retired not in css, f"a suppression rule for the retired block is back: {retired}"

    def test_the_agent_follows_the_conversation_into_the_thread_header(self):
        """Who this runs as is a fact about the thread, so it sits with the
        thread chrome. Its predecessor was a muted string trailing the composer,
        which is where it went unread."""
        html = self._html()
        assert 'id="chat-thread-agent"' in html
        assert html.index('id="chat-thread-header"') < html.index('id="chat-thread-agent"')
        assert html.index('id="chat-thread-agent"') < html.index('id="chat-messages"')
        js = self._js()
        assert "badge.hidden = !agent;" in js, "the badge shows for the default agent too"

    def test_the_hero_is_the_only_thing_that_recomposes(self):
        """Switching agents must recompose, not blink between two layouts.

        The orb and the composer hold still — they do not change between agents
        — and the four things that DO change settle together. The content is
        painted SYNCHRONOUSLY and the animation is decoration on top: an
        earlier version deferred the paint into `requestAnimationFrame` so the
        transition had a start state, and rAF does not fire in a hidden tab, so
        a switch made just before the tab went to the background left the
        identity saying one thing and the description another.
        """
        js = self._js()
        block = js[js.index("function _renderAgentHero(") :]
        block = block[: block.index("\n}\n")]
        assert "paint();\n  if (!animate) return;" in block, "the content waits on the animation again"
        assert "void el.offsetWidth" in block, "no reflow, so the settle cannot restart"
        assert "cld-settle" in block
        from pathlib import Path

        css = Path("app/web/static/style-custom.css").read_text(encoding="utf-8")
        assert "@keyframes cldSettle" in css
        assert "prefers-reduced-motion" in css.split("@keyframes cldSettle", 1)[1][:600]

    def test_the_selector_offers_only_agents_the_caller_owns(self):
        """``GET /api/v1/agents`` also returns agents merely SHARED with the
        caller, but ``_resolve_agent_id`` resolves a slug against their OWN rows
        only — so offering a shared agent would 404 on click."""
        js = self._js()
        block = js[js.index("async function _refreshAgents()") :]
        block = block[: block.index("\n}")]
        assert "a.mine" in block and "a.slug" in block, "a shared agent is offered again; it would 404 on click"

    def test_the_selector_offers_ready_agents_only(self):
        """A draft is unfinished by its author's own say-so, so it is not
        something to start a conversation with; /agents is where drafts belong.

        The DEFAULT agent is the one thing this filter must not catch. It is
        seeded lazily and can carry ``status: "draft"`` in the window before
        `get_or_create_default` promotes it — and dropping it from the cache
        would make `_namedAgentForSession` mistake a plain chat for a named one
        and badge it.
        """
        js = self._js()
        block = js[js.index("async function _refreshAgents()") :]
        block = block[: block.index("\n}")]
        assert 'a.status === "ready"' in block, "drafts are offered again"
        assert "a.is_default" in block, (
            "the default agent is filtered out with the drafts, so a plain chat would be badged as a named agent"
        )

    def test_the_identity_keys_on_turns_not_on_session_existence(self):
        """A session row exists the moment "+ New chat" is clicked, so keying
        the thread chrome on that would stage a conversation that has not
        started. The rule is "has this conversation started"."""
        js = self._js()
        helper = js[js.index("function _markConversationStarted()") :]
        helper = helper[: helper.index("\n}")]
        assert "_sessionHasTurns = true;" in helper, "the helper stopped raising the flag"
        assert js.count("_markConversationStarted();") >= 2, (
            "the turns flag is no longer raised on both submit and history hydration"
        )

    def test_the_settled_agent_survives_the_session_open_a_submit_triggers(self):
        """Two openSession paths reset the flag, and both bit once.

        `submitUserMessage` -> `ensureWsReady` re-enters openSession for the
        CURRENT session when the socket is closed (handled by the
        `_switchingSession` check), and for a brand-new chat it CREATES the
        session first — so openSession sees an id it has never opened and the
        switch check does not save it. The flag is re-asserted after the await,
        alongside the `hideCapabilities()` that exists for the same reason.
        """
        js = self._js()
        assert "const _switchingSession = currentChatId !== chatId;" in js
        assert "if (_switchingSession) _sessionHasTurns = false;" in js
        block = js[js.index("    await ensureWsReady(") :]
        block = block[: block.index("} catch (err) {")]
        assert "_markConversationStarted();" in block, (
            "a first submit creates the session, so openSession resets the flag "
            "and the thread chrome flips back to the empty-state hero mid-send"
        )

    def test_starting_an_agent_chat_does_not_stage_a_conversation(self):
        """Picking an agent goes through `newChat()` — it needs a session to run
        the agent as — and `openSession` used to title EVERY session it opened,
        "Untitled chat" when there was nothing better. That put `.has-thread` on
        the shell, so starting an agent chat from the dashboard redrew the page
        as a conversation that did not exist: thread header, Copy transcript,
        composer at the foot, dashboard still underneath.
        """
        js = self._js()
        opened = js[js.index("async function openSession(") :]
        opened = opened[: opened.index("_syncAgentIdentity();")]
        assert '"Untitled chat"' not in opened, (
            "openSession titles every session again, so picking an agent re-enters "
            "the conversation layout on an empty dashboard"
        )
        assert "setThreadTitle(meta && meta.title ? meta.title : null);" in opened, (
            "a session with no title of its own must open without thread chrome"
        )
        helper = js[js.index("function _markConversationStarted()") :]
        helper = helper[: helper.index("\n}")]
        assert "setThreadTitle(" in helper, "the header no longer follows the turns flag"

    def test_a_starter_SENDS_unless_the_question_has_a_blank_in_it(self):
        """Clicking a suggestion asks it. Only a question with a declared
        blank prefills instead.

        These prefilled for a release, on the argument that a starter is a
        first draft the reader can edit. In practice it made every suggestion
        a two-step — click, look back up at the composer, find send — for a
        question that was already complete and already answerable. The reader
        asked for it by clicking it; making them confirm twice is friction,
        not consent.

        The exception is authored, not inferred: a question containing
        ``{{period}}`` would otherwise send a question nobody wrote, so it
        lands in the composer with the placeholder SELECTED and the next
        keystroke replaces it. The author decides per question by writing the
        braces, which is what stops the exception drifting back into being the
        rule.
        """
        js = self._js()
        assert "export function fillComposer(text, opts)" in js, "no shared prefill helper"
        block = js[js.index("export function fillComposer(text, opts)") :]
        block = block[: block.index("\n}\n")]
        # Assigned through the one programmatic setter (it resyncs the
        # fold-comment note and drops a stale chip seed), then focused.
        assert "_setComposerText(el, text);" in block and "el.focus()" in block
        assert "submitUserMessage" not in block, "the prefill helper sends"
        # A caret at the end for an ordinary prefill; a SELECTION only when the
        # caller names the span of a placeholder.
        assert "opts && opts.select" in block, "the placeholder span is ignored"
        # And with no span, the caret goes to the END. Dropping this let a
        # regression through where the /chat?q=… deep link would select the
        # whole seeded question and the reader's first keystroke wiped it.
        assert "el.value.length" in block, "an ordinary prefill no longer parks the caret at the end"

        from pathlib import Path

        dash = Path("app/web/static/js/chat_dashboard.js").read_text(encoding="utf-8")
        run = dash[dash.index("function _runAction(action)") :]
        run = run[: run.index("\n}\n")]
        code = "\n".join(ln for ln in run.splitlines() if not ln.lstrip().startswith("//"))
        # Send is the default path: the plain-question branch reaches
        # `_submitPrompt` before it would ever reach `_fillComposer`.
        # The plain-question path reaches submit, and reaches it FIRST: the
        # prefill call that precedes it is inside the placeholder branch,
        # which returns. An ordering assertion alone cannot fail here (the
        # early return guarantees it), so pin the branch instead.
        assert "_submitPrompt(text)" in code, "a starter click no longer sends"
        head = code[: code.index("_submitPrompt(text)")]
        assert "resolvePlaceholders" in head and "return;" in head, (
            "the prefill exception is no longer a guarded branch in front of send"
        )

    # The placeholder rule itself is covered by
    # tests/test_chat_starter_placeholders.py, which RUNS the parser under
    # node. A scan of this file used to stand here and asserted only that the
    # function existed and contained no stray braces — which is exactly why
    # the pattern's catastrophic backtracking (76s of frozen UI on an
    # unterminated `{{`) and its silent leak of a second `{{placeholder}}`
    # onto the face of a card both got past it.

    def test_an_opener_reads_as_something_a_person_would_type(self):
        """A card's opener becomes the reader's OWN message.

        This mattered under prefill, because the text landed in their input
        box. It matters more now that a click sends: the opener is rendered
        in the user's bubble, in their voice. A 60-word instruction telling
        the assistant how to behave ("Be concrete about the order", "Do not
        guess at a person's name") is not something anyone types, and reading
        it back as your own words is worse than reading it in a field you
        could still edit.
        """
        from pathlib import Path

        dash = Path("app/web/static/js/chat_dashboard.js").read_text(encoding="utf-8")
        import re

        openers = re.findall(r'opener:\s*"([^"]+)"', dash)
        assert openers, "no openers found — the shape of this test is stale"
        for o in openers:
            assert len(o.split()) <= 25, f"an opener is still model-facing prose: {o[:60]}…"
            assert "Ask me" not in o, f"an opener still opens an interview instead of asking: {o[:60]}…"

    def test_the_generic_category_cards_are_gone(self):
        """A category cannot be answered, only narrowed — which is why all four
        of them opened with "Ask me which…", so a click bought an interview.
        They were also identical on every deployment, naming data a given
        instance may not have."""
        from pathlib import Path

        dash = Path("app/web/static/js/chat_dashboard.js").read_text(encoding="utf-8")
        # Comments stripped: the note explaining the removal names all four,
        # and a naive search finds the explanation instead of a live card.
        code = "\n".join(ln for ln in dash.splitlines() if not ln.lstrip().startswith("//"))
        for retired in (
            '"Summarize a document"',
            '"Find an owner or expert"',
            '"Explain a metric or term"',
            '"Compare revenue trends"',
        ):
            assert retired not in code, f"a generic category card is back: {retired}"
        # …and nothing took their place. `TASKS` (their empty successor) is
        # gone with the client-side builder that fell through to it: the only
        # content defined here is the two product questions for a reader who
        # can reach no data, and every data question comes from the server
        # having checked that it can be answered.
        assert "const TASKS" not in code, (
            "a client-side generic fallback set is back — four questions this "
            "deployment cannot answer are worse than an empty slot"
        )
        # `admin_access_picture` later made these ANSWERABLE, and they were
        # offered again for one round before coming back out: answerable was
        # never the whole test. This is the landing page of a data-analysis
        # product, and a governance chore is not what it should ask on behalf
        # of a reader who came to ask about their business. The state that held
        # them takes metric-derived questions now.
        assert "ADMIN_TASKS" not in code, (
            "the admin governance cards are back on the landing; the access "
            "picture belongs at /admin/access and to anyone who types the "
            "question, not to the first screen's four slots"
        )

    def test_picking_an_agent_spends_no_session(self):
        """Browsing agents must be free.

        Picking used to call `newChat(slug)` — a POST, immediately, per click —
        so the one obvious thing to do with an agent picker (try three, see
        which fits) cost three sessions in about four seconds and the
        concurrency cap refused the third. That cost is why the control had to
        be small and apologetic, and it is what stopped the empty state from
        being per-agent at all.

        `ensureWsReady` already creates the session lazily on the first send,
        so the slug waits there. Nothing is bound until a message goes, and
        `chat_sessions.agent_id` is still written exactly once, at that INSERT.
        """
        js = self._js()
        choose = js[js.index("    const choose = () => {") :]
        choose = choose[: choose.index("_renderAgentHero({ animate: true });") + 40]
        # Comments stripped: this handler's own note explains what it USED to
        # call, and a naive substring search finds that instead of a real call.
        code = "\n".join(ln for ln in choose.splitlines() if not ln.lstrip().startswith("//"))
        assert "newChat(" not in code, "picking an agent still spends a session"
        assert "_pendingAgentSlug = a.slug || null;" in choose
        assert "_renderAgentHero({ animate: true })" in choose, (
            "the empty state does not recompose for the agent that was picked"
        )
        ready = js[js.index("async function ensureWsReady(") :]
        ready = ready[: ready.index("\n}\n")]
        assert "newChat(_pendingAgentSlug || undefined)" in ready, (
            "the held choice never reaches the session the first message creates"
        )

    def test_send_joins_an_in_flight_upload_chat_instead_of_racing_it(self):
        """An upload on a fresh landing (TEAG-212, `_ensureUploadChatId`)
        creates its own chat asynchronously, ahead of any send. Pressing Send
        while that creation is still in flight must join THAT chat, not start
        an independent `newChat()` — two concurrent creates each open their
        own session, and whichever resolves last wins `currentChatId` while
        the upload stays scoped to the one it made itself (#2869, round 5)."""
        js = self._js()
        ready = js[js.index("async function ensureWsReady(") :]
        ready = ready[: ready.index("\n}\n")]
        no_chat_branch = ready[ready.index("} else if (currentChatId)") :]
        assert "_pendingUploadChatId" in no_chat_branch, (
            "ensureWsReady's no-current-chat fallback must check for an "
            "upload's own in-flight chat creation before starting a new one"
        )
        assert no_chat_branch.index("_pendingUploadChatId") < no_chat_branch.index(
            "newChat(_pendingAgentSlug || undefined)"
        ), "the shared in-flight creation must be checked before falling back to a fresh newChat()"

    def test_an_empty_agent_session_opens_with_the_authored_greeting(self):
        """``agents.greeting`` (v110) was authored in the builder and previewed
        there, but no real chat window ever rendered it. Client-side by design:
        generating a hello through the model would force a sandbox spawn and
        burn a turn before the user has typed anything."""
        js = self._js()
        assert 'renderMessage({ role: "assistant", content: agent.greeting })' in js

    def test_the_greeting_waits_for_the_agent_list_instead_of_racing_it(self):
        """The `/chat?agent=` deep link and a starter chip both open a session
        within the same tick as the `/api/v1/agents` fetch."""
        js = self._js()
        # Not a single concatenated literal: TEAG-158/Devin Review on #2814
        # inserted a generation check + the skeleton's clear between the
        # await and the lookup, so only the ORDER is load-bearing here.
        idx_await = js.index("await _agentsLoaded;")
        idx_lookup = js.index("const agent = _agentById(_currentAgentId);")
        assert 0 < idx_await < idx_lookup


class TestTheSessionListSaysWhoAnswered:
    """The agent's NAME on the wire, not just its id.

    `agent_id` alone forced every renderer to fetch `/api/v1/agents` and join
    it itself. `rail_history.js` — which draws this same list on every page
    except /chat — never did, so the rail could not name an agent at all; and
    the join is wrong even where it happens, because that endpoint filters
    soft-deleted agents out.

    See `app.chat.agent_display` for the resolution these three fields are a
    projection of.
    """

    def test_a_named_agent_is_named(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Delivery Health")
        created = _chat_or_skip(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_name"] == "Delivery Health"
        assert row["agent_is_default"] is False
        assert row["agent_deleted"] is False

    def test_the_default_agent_says_so(self, seeded_app):
        """The seeded default row is literally named "Default", so the flag —
        not the name — is what a client keys the instance's own brand on."""
        created = _chat_or_skip(seeded_app, surface="web")
        assert created.status_code == 201, created.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_is_default"] is True

    def test_a_deleted_agent_keeps_its_name(self, seeded_app):
        """The bug this fixes: agents are SOFT-deleted, so the name survives —
        but resolving through the live-agents list dropped it, and `/chats`
        then relabelled the conversation as the DEFAULT agent's. That is a
        false claim about who answered, built out of information we still hold.
        """
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Revenue QA")
        created = _chat_or_skip(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        gone = seeded_app["client"].delete(f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"]))
        assert gone.status_code == 204, gone.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_name"] == "Revenue QA", (
            "a deleted agent's conversations lost the name the database still holds"
        )
        assert row["agent_deleted"] is True
        assert row["agent_is_default"] is False, "a deleted agent must not fall back to reading as the default agent"
        # The desktop client's label on the SAME row must agree: two fields on
        # one row disagreeing about who answered is the bug in another coat.
        assert row["agent_label"] == "Revenue QA", "agent_label relabelled a deleted agent's conversation"

    def test_a_session_with_no_agent_claims_nothing(self, seeded_app):
        """Sessions predating the column, and a /skills Preview's scratch
        identity, both resolve to no name — the honest answer, and the one
        every renderer already has to handle."""
        from app.chat.agent_display import resolve_agent_display

        assert resolve_agent_display("analyst1", [None]) == {}
        assert resolve_agent_display("analyst1", ["no-such-agent"]) == {}


def _listed_row(seeded_app, session_id: str) -> dict:
    listed = seeded_app["client"].get("/api/chat/sessions", headers=_auth(seeded_app["analyst_token"]))
    assert listed.status_code == 200, listed.text
    row = next((s for s in listed.json() if s["id"] == session_id), None)
    assert row is not None, "the just-created session is missing from the list"
    return row


class TestTheListRendersWhoAnswered:
    """The two JavaScript renderers of the conversation list.

    Structural, in the same style as `TestTheComposerPicker` above: the rule
    these pin is that the rail's renderer and /chat's renderer draw the SAME
    row. They diverged before — the rail could not name an agent at all — and
    the only thing stopping them diverging again is that both call one shared
    component.
    """

    @staticmethod
    def _read(name: str) -> str:
        from pathlib import Path

        return Path(f"app/web/static/js/{name}").read_text(encoding="utf-8")

    def test_both_renderers_draw_the_shared_mark(self):
        for name in ("chat.js", "rail_history.js"):
            js = self._read(name)
            assert "window.agentMark" in js and ".el(s)" in js, (
                f"{name} no longer draws the shared agent mark, so its rows disagree "
                "with the other renderer's about who answered"
            )

    def test_neither_renderer_derives_the_monogram_itself(self):
        """`agent_initials` is derived once, on the server
        (`app.chat.agent_display.initials`), because a Jinja surface draws this
        mark too. A JavaScript copy of the rule would diverge on exactly the
        inputs nobody tests — emoji, one-word names, non-Latin scripts."""
        for name in ("chat.js", "rail_history.js", "components/agent_mark.js"):
            js = self._read(name)
            assert "toUpperCase()" not in js.split("agent_initials")[-1][:400], (
                f"{name} looks like it derives initials in the browser"
            )

    def test_automated_runs_stay_out_of_the_recent_feed(self):
        """A scheduled run creates a real session owned by the caller, so one
        agent on a daily cadence puts thirty conversations a month into a
        five-row feed whose job is resuming the caller's OWN work."""
        assert "_isBackgroundRun(s)" in self._read("chat.js")
        assert "!s.unattended" in self._read("rail_history.js")

    def test_neither_renderer_decides_that_from_the_surface(self):
        """`agnes chat <slug>` opens a `Surface.API` session exactly as a
        schedule does, so keying on the transport dropped a conversation
        someone was actively typing out of their own sidebar. The server
        answers it from the run's own trigger instead."""
        # `s.surface` with the property access, so the prose explaining WHY
        # this is wrong (which quotes the old expression) does not match.
        for name in ("chat.js", "rail_history.js"):
            js = self._read(name)
            assert 's.surface === "api"' not in js, f"{name} decides 'unattended' from the transport again"
            assert 's.surface !== "api"' not in js, f"{name} decides 'unattended' from the transport again"

    def test_the_open_conversation_is_exempt_from_that_filter(self):
        """Being inside a conversation that is missing from the list beside it
        reads as a bug, so /chat's copy of the rule keeps the open row."""
        js = self._read("chat.js")
        body = js[js.index("function _isBackgroundRun") :]
        body = body[: body.index("\n}")]
        assert "currentChatId" in body

    def test_the_mark_is_never_the_only_signal(self):
        """The tile is `aria-hidden`, so the agent has to reach a screen reader
        (and a hover) some other way — `describe` is that way, and a renderer
        that stops calling it leaves a monogram standing alone."""
        for name in ("chat.js", "rail_history.js"):
            assert "describe(" in self._read(name)


class TestAnUncommittedPickDoesNotOutliveItsLanding:
    """Picking an agent on the empty state holds a slug and spends nothing —
    that is the point of `choose()` above. What was missing is the other end:
    nothing ever let it go.

    `_selectedAgent` hides the pick while a session is open, so the stale
    value was invisible right up to the moment the reader cleared or archived
    that session — and then the landing came back showing an agent they had
    picked some time ago, and the next message bound to it. Caught in review on
    #2389.
    """

    def _js(self) -> str:
        from pathlib import Path

        return Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

    def test_a_DIFFERENT_session_becoming_current_forgets_the_pick(self):
        """In `openSession`, immediately after the assignment — the pick is
        either the one this session was created from (spent) or belongs to a
        conversation the reader has left (superseded).

        Gated on `_switchingSession`: the WebSocket recovery path re-opens
        the CURRENT session (`reconnecting: true`), and an unconditional
        clear there dropped a pick the reader was still looking at on an
        empty landing, so the next message ran under the old agent."""
        js = self._js()
        window = js[js.index("  if (_switchingSession) _resetWsReconnect();") :][:900]
        assert "currentChatId = chatId;" in window
        assert "if (_switchingSession) _clearPendingAgent();" in window
        assert "\n  _clearPendingAgent();" not in window, "an unconditional clear wipes the pick on reconnect"
        assert window.index("currentChatId = chatId;") < window.index("_clearPendingAgent();")

    def test_a_new_chat_gesture_forgets_it_even_when_the_create_fails(self):
        js = self._js()
        window = js[js.index("async function startNewChatFromGesture() {") :][:1400]
        assert "_clearPendingAgent();" in window

    def test_clearing_it_drops_both_halves(self):
        """The slug is what `ensureWsReady` sends; the id is what the hero
        renders. Leaving either behind shows one agent and starts another."""
        import json
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:  # pragma: no cover - environment dependent
            pytest.skip("node is not available")
        js = self._js()
        start = js.index("function _clearPendingAgent() {")
        body = js[start : js.index("\n}\n", start) + 3]
        script = (
            "let _pendingAgentSlug = 'revenue';\n"
            "let _pendingAgentId = 'agt_1';\n"
            f"{body}\n"
            "_clearPendingAgent();\n"
            "console.log(JSON.stringify([_pendingAgentSlug, _pendingAgentId]));"
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
        assert json.loads(out.stdout) == [None, None]
