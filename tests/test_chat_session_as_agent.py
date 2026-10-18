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

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _chat_granted(seeded_app):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    group = UserGroupsRepository(conn).create(name="chat-users", description="chat", created_by="test")
    UserGroupMembersRepository(conn).add_member("analyst1", group["id"], source="admin", added_by="test")
    ResourceGrantsRepository(conn).create(
        group_id=group["id"], resource_type="chat", resource_id="chat", assigned_by="test", requirement="required"
    )
    conn.close()

    from app.chat.persistence import ChatRepository
    from tests.test_chat_api import _make_mock_manager

    app = seeded_app["client"].app
    app.state.chat_repo = ChatRepository(get_system_db())
    app.state.chat_manager = _make_mock_manager(app.state.chat_repo)


def _make_agent(seeded_app, token: str, name: str) -> dict:
    resp = seeded_app["client"].post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _open_chat(seeded_app, **body):
    return seeded_app["client"].post("/api/chat/sessions", json=body, headers=_auth(seeded_app["analyst_token"]))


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
        resp = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        assert row is not None
        assert row.agent_id == agent["id"], (
            "the session was attributed to the default agent, so the persona the caller built is not the one running"
        )

    def test_no_slug_still_uses_the_default_agent(self, seeded_app):
        """The pre-existing path, unchanged — every old session depends on it."""
        resp = _open_chat(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo, chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        default_id = agents_repo().get_or_create_default("analyst1")["id"]
        assert row.agent_id == default_id


class TestOwnership:
    def test_an_unknown_slug_is_refused(self, seeded_app):
        resp = _open_chat(seeded_app, surface="web", agent_slug="no-such-agent")
        assert resp.status_code == 404

    def test_another_users_agent_is_refused(self, seeded_app):
        """Owner-scoped lookup: the admin's agent must not resolve for the
        analyst by SLUG — a slug is only meaningful in its owner's own
        namespace (see ``test_a_shared_agent_is_accepted_by_id`` below for
        the id-shaped, actually-shared case)."""
        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Admins Agent")
        resp = _open_chat(seeded_app, surface="web", agent_slug=theirs["slug"])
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

        resp = _open_chat(seeded_app, surface="web", agent_slug=theirs["id"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        assert row.agent_id == theirs["id"]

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
            guarded = "_reject_restricted_principal(user" in body or "_hide_restricted_principal(user" in body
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
        resp = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text
        assert resp.json().get("agent_id") == agent["id"]

    def test_the_default_path_reports_the_default_agent(self, seeded_app):
        """Never null: an unnamed web session is attributed to the default
        agent, so a client tells "named" from "default" by comparing against the
        ``is_default`` row in ``GET /api/v1/agents`` — not by null-checking here."""
        resp = _open_chat(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo

        assert resp.json().get("agent_id") == agents_repo().get_or_create_default("analyst1")["id"]

    def test_listing_sessions_reports_each_agent(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Listed On The Wire")
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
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
        assert "_pendingAgentSlug = _agentPostKey(a);" in choose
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
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_name"] == "Delivery Health"
        assert row["agent_is_default"] is False
        assert row["agent_deleted"] is False

    def test_the_default_agent_says_so(self, seeded_app):
        """The seeded default row is literally named "Default", so the flag —
        not the name — is what a client keys the instance's own brand on."""
        created = _open_chat(seeded_app, surface="web")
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
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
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


class TestAnAgentConversationOpensItsPanelFromTheHeader:
    """A main conversation or topic row is synthesized client-side (the
    sessions list hides them) without `agent_name` / `agent_is_default`, so the
    header painter read it as "nothing to say", hid the chip and left the
    conversation with no way into its agent's panel."""

    def test_a_synthesized_agent_row_enables_the_opener(self):
        import json
        import shutil
        import subprocess
        from pathlib import Path

        node = shutil.which("node")
        if not node:  # pragma: no cover - environment dependent
            pytest.skip("node is not available")
        js = Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

        def block(signature: str) -> str:
            start = js.index(signature)
            return js[start : js.index("\n}\n", start) + 3]

        script = (
            "let _pendingAgentPanel = null;\n"
            "function _cancelPendingAgentPanel() {}\n"
            "class CustomEvent { constructor(t, o) { this.type = t; this.detail = o && o.detail; } }\n"
            "const document = { dispatchEvent() {} };\n"
            "const window = { railAgents: { rowForSession: (id) => id === 'main-1' ? { agent_name: 'Channel tester' } : null } };\n"
            "const _agentById = (id) => id === 'agt-1' ? { id, name: 'Channel tester', is_default: false } : null;\n"
            f"{block('function _agentIdentityMeta(meta) {')}\n"
            f"{block('function _paintAgentPanelOpener(badge, meta) {')}\n"
            "const mk = () => ({ dataset: {}, setAttribute() {}, removeAttribute() {} });\n"
            "const out = {};\n"
            "const main = mk();\n"
            "_paintAgentPanelOpener(main, _agentIdentityMeta({ id: 'main-1', agent_id: 'agt-1', agent_thread: 'main' }));\n"
            "out.main = main.dataset.agentPanel || null;\n"
            "const plain = mk();\n"
            "_paintAgentPanelOpener(plain, _agentIdentityMeta({ id: 's', agent_id: 'dflt', agent_is_default: true }));\n"
            "out.plain = plain.dataset.agentPanel || null;\n"
            "console.log(JSON.stringify(out));"
        )
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
        assert json.loads(out.stdout) == {"main": "agt-1", "plain": None}
